import { ref } from 'vue'

export type ToastTone = 'ok' | 'warn' | 'err'

export type ToastItem = {
  id: number
  text: string
  tone: ToastTone
}

const current = ref<ToastItem | null>(null)
let timer: ReturnType<typeof setTimeout> | null = null
let seq = 0

/** 全局轻提示：约 2.8 秒自动消失，不占页面常驻横幅。 */
export function showToast(text: string, tone: ToastTone = 'ok', ms = 2800) {
  const t = String(text || '').trim()
  if (!t) return
  current.value = { id: ++seq, text: t, tone }
  if (timer) clearTimeout(timer)
  timer = setTimeout(() => {
    current.value = null
    timer = null
  }, ms)
}

export const toast = {
  show: showToast,
  ok: (text: string, ms?: number) => showToast(text, 'ok', ms),
  warn: (text: string, ms?: number) => showToast(text, 'warn', ms),
  err: (text: string, ms?: number) => showToast(text, 'err', ms),
}

export function useToastState() {
  return current
}
