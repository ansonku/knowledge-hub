import os
import unittest
from pathlib import Path

import cv2
import numpy as np

from app import face


def jpeg(width=64, height=48, color=(40, 90, 200)):
    image = np.zeros((height, width, 3), np.uint8)
    image[:] = color
    return cv2.imencode(".jpg", image)[1].tobytes()


class DecodeTests(unittest.TestCase):
    def test_pictures_are_decoded_and_junk_refused(self):
        self.assertEqual(face.decode(jpeg()).shape, (48, 64, 3))
        for data in (b"", b"not a picture", jpeg()[:20]):
            with self.assertRaises(face.BadImage):
                face.decode(data)

    def test_very_large_pictures_are_refused(self):
        with self.assertRaises(face.BadImage):
            face.decode(jpeg(face.MAX_SIDE + 1, 8))


class GeometryTests(unittest.TestCase):
    def test_letterbox_keeps_the_aspect_and_reports_the_scale(self):
        canvas, scale = face.letterbox(np.full((320, 1280, 3), 255, np.uint8))
        self.assertEqual(canvas.shape, (640, 640, 3))
        self.assertAlmostEqual(scale, 0.5)
        self.assertEqual(int(canvas[100, 100, 0]), 255)
        self.assertEqual(int(canvas[400, 100, 0]), 0)

    def test_anchor_centers_go_row_by_row_twice_each(self):
        centers = face.anchor_centers(32)
        self.assertEqual(centers.shape, (20 * 20 * 2, 2))
        self.assertEqual(centers[:4].tolist(), [[0, 0], [0, 0], [32, 0], [32, 0]])
        self.assertEqual(centers[40].tolist(), [0, 32])

    def test_nms_keeps_the_best_of_overlapping_boxes(self):
        boxes = np.array([[0, 0, 10, 10], [1, 1, 11, 11], [50, 50, 60, 60]], np.float32)
        self.assertEqual(face.nms(boxes, np.array([0.6, 0.9, 0.7])), [1, 2])

    def test_detections_are_decoded_into_picture_pixels(self):
        outputs = []
        for stride in face.STRIDES:
            outputs.append(np.zeros(((640 // stride) ** 2 * 2, 1), np.float32))
        # One confident anchor at stride 16, cell (x=10, y=5): centre (160, 80) in the 640 × 640 input.
        anchor = (5 * 40 + 10) * 2
        outputs[1][anchor] = 0.9
        for stride in face.STRIDES:
            outputs.append(np.ones(((640 // stride) ** 2 * 2, 4), np.float32))
        for stride in face.STRIDES:
            outputs.append(np.zeros(((640 // stride) ** 2 * 2, 10), np.float32))
        boxes, scores, points = face.decode_detections(outputs, scale=0.5)
        self.assertEqual(scores.tolist(), [np.float32(0.9)])
        # Distances of 1 cell (16 px) each way, then back to the picture's scale.
        self.assertEqual(boxes[0].tolist(), [288, 128, 352, 192])
        self.assertEqual(points.shape, (1, 5, 2))
        self.assertEqual(points[0][0].tolist(), [320, 160])

    def test_no_detection_gives_empty_arrays(self):
        outputs = [np.zeros(((640 // s) ** 2 * 2, n), np.float32) for n in (1, 4, 10) for s in face.STRIDES]
        boxes, scores, points = face.decode_detections(outputs, scale=1.0)
        self.assertEqual((boxes.shape, scores.shape, points.shape), ((0, 4), (0,), (0, 5, 2)))

    def test_similarity_transform_finds_rotation_scale_and_shift(self):
        angle, scale, shift = np.radians(20), 0.7, np.array([5.0, -3.0])
        rotation = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
        source = (face.TEMPLATE - shift) @ np.linalg.inv(scale * rotation).T
        matrix = face.similarity_transform(source)
        moved = source @ matrix[:, :2].T + matrix[:, 2]
        np.testing.assert_allclose(moved, face.TEMPLATE, atol=1e-3)

    def test_quality_measures_size_sharpness_and_turn(self):
        points = np.array([[40, 50], [60, 50], [50, 60], [42, 70], [58, 70]], np.float32)
        flat = np.full((112, 112, 3), 128, np.uint8)
        noisy = np.random.default_rng(1).integers(0, 255, (112, 112, 3), dtype=np.uint8)
        straight = face.quality(np.array([30, 30, 80, 90]), points, flat)
        self.assertEqual((straight["size"], straight["blur"], straight["yaw"]), (50, 0.0, 0.0))
        self.assertGreater(face.quality(np.array([0, 0, 10, 10]), points, noisy)["blur"], 1000)
        turned = points.copy()
        turned[2, 0] = 60
        self.assertAlmostEqual(face.quality(np.array([0, 0, 10, 10]), turned, flat)["yaw"], 90.0)


class FakeModels:
    """Two faces at fixed places, vectors from the aligned pixels' mean so the pipeline's plumbing shows."""

    def detect(self, image):
        boxes = np.array([[10, 10, 30, 34], [-5, 20, 20, 60]], np.float32)
        points = np.array([[[15, 18], [25, 18], [20, 23], [16, 28], [24, 28]]] * 2, np.float32)
        return boxes, np.array([0.91, 0.62], np.float32), points

    def embed(self, faces):
        vectors = np.ones((len(faces), 512), np.float32)
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


class AnalyzeTests(unittest.TestCase):
    def test_faces_come_back_as_fractions_with_unit_vectors(self):
        result = face.analyze(FakeModels(), jpeg(100, 80))
        self.assertEqual((result["width"], result["height"], len(result["faces"])), (100, 80, 2))
        first, second = result["faces"]
        self.assertEqual(first["box"], [0.1, 0.125, 0.2, 0.3])
        self.assertEqual(first["landmarks"][0], [0.15, 0.225])
        self.assertAlmostEqual(float(np.linalg.norm(first["embedding"])), 1.0, places=5)
        # A box past the edge is clipped to the picture.
        self.assertEqual(second["box"][0], 0.0)
        self.assertEqual(set(first["quality"]), {"size", "blur", "yaw"})

    @unittest.skipUnless(os.environ.get("AI_TEST_MODELS") and os.environ.get("AI_TEST_PEOPLE"),
                         "set AI_TEST_MODELS (a buffalo_l folder) and AI_TEST_PEOPLE (folders of one person's photos)")
    def test_real_models_tell_people_apart(self):
        """Not in CI: the models are not in the repository. Same person > 0.4, different people < 0.3 on average."""
        models = face.Models(Path(os.environ["AI_TEST_MODELS"]) / "det_10g.onnx",
                             Path(os.environ["AI_TEST_MODELS"]) / "w600k_r50.onnx")
        people = {}
        for folder in sorted(Path(os.environ["AI_TEST_PEOPLE"]).iterdir()):
            vectors = []
            for picture in sorted(folder.iterdir()):
                found = face.analyze(models, picture.read_bytes())["faces"]
                if found:
                    vectors.append(max(found, key=lambda item: item["quality"]["size"])["embedding"])
            people[folder.name] = np.array(vectors)
        same = [float((v @ v.T)[~np.eye(len(v), dtype=bool)].mean()) for v in people.values() if len(v) > 1]
        names = list(people)
        other = [float(np.mean(people[a] @ people[b].T)) for i, a in enumerate(names) for b in names[i + 1:]]
        print("same person:", same, "different people:", other)
        self.assertGreater(min(same), 0.4)
        self.assertLess(max(other), 0.3)
