"""face.detect, face.landmark, face.align, face.embed, face.quality and face.analyze (docs/docs/AI_SERVICE_PLAN.md).

SCRFD finds faces and five landmarks (eyes, nose tip, mouth corners); each face is turned upright onto ArcFace's
112 × 112 template with a similarity transform, and ArcFace gives a 512-number vector, scaled to length 1 so that
comparing two faces is a dot product. The pre- and post-processing follow InsightFace's own (MIT) code."""
import math
import os

os.environ.setdefault("OPENCV_IO_MAX_IMAGE_PIXELS", str(50_000_000))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

DETECT_SIZE = 640
DETECT_THRESHOLD = 0.5
NMS_THRESHOLD = 0.4
STRIDES = (8, 16, 32)
ANCHORS = 2
MAX_SIDE = 4096
# Where ArcFace expects the five landmarks in its 112 × 112 input.
TEMPLATE = np.array(
    [[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]],
    dtype=np.float32,
)


class BadImage(ValueError):
    pass


def decode(data):
    """BGR pixels of a JPEG, PNG or WebP. Raises BadImage."""
    if not data:
        raise BadImage("沒有圖片")
    pixels = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if pixels is None:
        raise BadImage("圖片無法讀取")
    if max(pixels.shape[:2]) > MAX_SIDE:
        raise BadImage(f"圖片太大（長邊上限 {MAX_SIDE} px）")
    return pixels


# ---- face.detect and face.landmark (SCRFD) -----------------------------------------------------------------
def letterbox(image, size=DETECT_SIZE):
    """The picture scaled to fit size × size, in the top-left corner, and the scale used."""
    height, width = image.shape[:2]
    scale = size / max(height, width)
    resized = cv2.resize(image, (max(1, round(width * scale)), max(1, round(height * scale))))
    canvas = np.zeros((size, size, 3), dtype=np.uint8)
    canvas[: resized.shape[0], : resized.shape[1]] = resized
    return canvas, scale


def anchor_centers(stride, size=DETECT_SIZE):
    cells = size // stride
    centers = np.stack(np.mgrid[:cells, :cells][::-1], axis=-1).astype(np.float32)
    centers = (centers * stride).reshape(-1, 2)
    return np.repeat(centers, ANCHORS, axis=0)


def distance_to_box(centers, distances):
    return np.stack([centers[:, 0] - distances[:, 0], centers[:, 1] - distances[:, 1],
                     centers[:, 0] + distances[:, 2], centers[:, 1] + distances[:, 3]], axis=-1)


def distance_to_points(centers, distances):
    points = [np.stack([centers[:, 0] + distances[:, i], centers[:, 1] + distances[:, i + 1]], axis=-1)
              for i in range(0, distances.shape[1], 2)]
    return np.stack(points, axis=1)


def nms(boxes, scores, threshold=NMS_THRESHOLD):
    """Indexes of the boxes kept, best first."""
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        best = order[0]
        keep.append(int(best))
        width = np.maximum(0.0, np.minimum(x2[best], x2[order[1:]]) - np.maximum(x1[best], x1[order[1:]]))
        height = np.maximum(0.0, np.minimum(y2[best], y2[order[1:]]) - np.maximum(y1[best], y1[order[1:]]))
        overlap = width * height / (areas[best] + areas[order[1:]] - width * height + 1e-9)
        order = order[1:][overlap <= threshold]
    return keep


def decode_detections(outputs, scale, threshold=DETECT_THRESHOLD):
    """SCRFD's nine outputs (scores, boxes, points for strides 8, 16, 32) → boxes, scores, landmarks in pixels."""
    outputs = [output[0] if output.ndim == 3 else output for output in outputs]
    boxes, scores, points = [], [], []
    for index, stride in enumerate(STRIDES):
        score = outputs[index].reshape(-1)
        centers = anchor_centers(stride)
        chosen = score >= threshold
        boxes.append(distance_to_box(centers, outputs[index + 3] * stride)[chosen])
        points.append(distance_to_points(centers, outputs[index + 6] * stride)[chosen])
        scores.append(score[chosen])
    boxes, scores, points = np.concatenate(boxes), np.concatenate(scores), np.concatenate(points)
    if not len(scores):
        return boxes.reshape(0, 4), scores, points.reshape(0, 5, 2)
    keep = nms(boxes, scores)
    return boxes[keep] / scale, scores[keep], points[keep] / scale


# ---- face.align --------------------------------------------------------------------------------------------
def similarity_transform(source, target=TEMPLATE):
    """The rotation, uniform scale and shift that best moves source points onto target points (Umeyama)."""
    source, target = np.asarray(source, np.float64), np.asarray(target, np.float64)
    source_mean, target_mean = source.mean(axis=0), target.mean(axis=0)
    source_centered, target_centered = source - source_mean, target - target_mean
    covariance = target_centered.T @ source_centered / len(source)
    u, s, vt = np.linalg.svd(covariance)
    sign = np.eye(2)
    if np.linalg.det(u) * np.linalg.det(vt) < 0:
        sign[1, 1] = -1
    rotation = u @ sign @ vt
    scale = np.trace(np.diag(s) @ sign) / source_centered.var(axis=0).sum()
    shift = target_mean - scale * rotation @ source_mean
    return np.hstack([scale * rotation, shift[:, None]]).astype(np.float32)


def align(image, landmarks):
    return cv2.warpAffine(image, similarity_transform(landmarks), (112, 112), borderValue=0.0)


# ---- face.quality ------------------------------------------------------------------------------------------
def quality(box, landmarks, aligned):
    """Width in pixels, sharpness (variance of the Laplacian of the aligned face) and a rough left-right turn."""
    left_eye, right_eye, nose = landmarks[0], landmarks[1], landmarks[2]
    half = max(1e-6, float(np.linalg.norm(right_eye - left_eye)) / 2)
    middle = (left_eye[0] + right_eye[0]) / 2
    turn = max(-1.0, min(1.0, float(nose[0] - middle) / half))
    gray = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY)
    return {
        "size": round(float(box[2] - box[0])),
        "blur": round(float(cv2.Laplacian(gray, cv2.CV_64F).var()), 1),
        "yaw": round(math.degrees(math.asin(turn)), 1),
    }


# ---- the models --------------------------------------------------------------------------------------------
class Models:
    """The two ONNX sessions of one package."""

    def __init__(self, detector_path, recognizer_path, threads=None):
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads or int(os.environ.get("AI_THREADS", "4"))
        options.inter_op_num_threads = 1
        providers = ["CPUExecutionProvider"]
        self.detector = onnxruntime.InferenceSession(str(detector_path), options, providers=providers)
        self.recognizer = onnxruntime.InferenceSession(str(recognizer_path), options, providers=providers)
        self.detector_input = self.detector.get_inputs()[0].name
        self.recognizer_input = self.recognizer.get_inputs()[0].name

    def detect(self, image):
        canvas, scale = letterbox(image)
        blob = cv2.dnn.blobFromImage(canvas, 1.0 / 128, (DETECT_SIZE, DETECT_SIZE), (127.5, 127.5, 127.5), swapRB=True)
        return decode_detections(self.detector.run(None, {self.detector_input: blob}), scale)

    def embed(self, faces):
        blob = cv2.dnn.blobFromImages(faces, 1.0 / 127.5, (112, 112), (127.5, 127.5, 127.5), swapRB=True)
        vectors = self.recognizer.run(None, {self.recognizer_input: blob})[0].astype(np.float32)
        return vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-12)


def analyze(models, data):
    """face.analyze: every face in the picture, with its box and landmarks as fractions of the picture's size."""
    image = decode(data)
    height, width = image.shape[:2]
    boxes, scores, landmarks = models.detect(image)
    aligned = [align(image, points) for points in landmarks]
    vectors = models.embed(aligned) if aligned else np.zeros((0, 512), np.float32)
    faces = []
    for box, score, points, face, vector in zip(boxes, scores, landmarks, aligned, vectors):
        clipped = np.clip(box, 0, [width, height, width, height])
        faces.append({
            "box": [round(float(clipped[0]) / width, 5), round(float(clipped[1]) / height, 5),
                    round(float(clipped[2] - clipped[0]) / width, 5), round(float(clipped[3] - clipped[1]) / height, 5)],
            "landmarks": [[round(float(x) / width, 5), round(float(y) / height, 5)] for x, y in points],
            "score": round(float(score), 4),
            "quality": quality(box, points, face),
            "embedding": vector,
        })
    return {"width": width, "height": height, "faces": faces}
