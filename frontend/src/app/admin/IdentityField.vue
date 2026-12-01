<script setup lang="ts">
// M7c R3: confirm who you are before a restore or reset — the authenticator code when the account has
// two-factor, otherwise the password (the server decides; this only shows the matching field).
import InputText from 'primevue/inputtext'

defineProps<{ mfa: boolean; disabled?: boolean; error?: string }>()
const value = defineModel<string>({ required: true })
</script>

<template>
  <fieldset class="identity">
    <legend>重新驗證身分</legend>
    <template v-if="mfa">
      <label for="identity-code">輸入驗證器 App 上的 6 位數驗證碼</label>
      <InputText id="identity-code" v-model="value" inputmode="numeric" autocomplete="one-time-code" maxlength="8" class="code"
        :disabled="disabled" :invalid="Boolean(error)" />
    </template>
    <template v-else>
      <label for="identity-password">輸入你的密碼</label>
      <InputText id="identity-password" v-model="value" type="password" autocomplete="current-password"
        :disabled="disabled" :invalid="Boolean(error)" />
    </template>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
  </fieldset>
</template>

<style scoped>
.identity { margin: 0; padding: var(--ui-space-3) var(--ui-space-4) var(--ui-space-4); border: 1px solid var(--ui-border); border-radius: var(--ui-radius-md); display: grid; gap: var(--ui-space-2); }
legend { padding: 0 var(--ui-space-2); font-weight: 600; font-size: var(--ui-text-sm); }
label { color: var(--ui-text-secondary); font-size: var(--ui-text-sm); }
.code { width: 11rem; font-family: var(--ui-font-mono); letter-spacing: .2em; }
.error { margin: 0; color: var(--ui-danger); font-size: var(--ui-text-sm); font-weight: 600; }
</style>
