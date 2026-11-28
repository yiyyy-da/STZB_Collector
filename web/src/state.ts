import { ref } from 'vue'
import { get, type Status } from './api'

export const status = ref<Status | null>(null)
export const statusError = ref('')
export const statusTime = ref<string | null>(null)
export const revision = ref(0)
export const streamState = ref('连接中')
let pending: Promise<void> | null = null
export function refreshStatus() {
  if (pending) return pending
  pending = (async () => {
    try {
      status.value = await get<Status>('/status')
      statusError.value = ''
      statusTime.value = new Date().toISOString()
    } catch (error) {
      statusError.value = String(error)
    } finally {
      pending = null
    }
  })()
  return pending
}
export function startUpdates() {
  let timer: ReturnType<typeof setTimeout> | undefined
  const source = new EventSource('/api/events')
  const refresh = () => {
    if (timer !== undefined) return
    timer = setTimeout(() => {
      timer = undefined
      revision.value++
      void refreshStatus()
    }, 250)
  }
  source.onopen = () => {
    streamState.value = '已连接'
    refresh()
  }
  source.onerror = () => {
    streamState.value = '已断开，正在重连；数据可能过期'
  }
  for (const name of [
    'capture.status',
    'battle.created',
    'battle.updated',
    'siege.created',
    'siege.updated',
    'season.cleanup',
    'season.changed',
    'resync.required',
  ])
    source.addEventListener(name, refresh)
  const poll = setInterval(() => {
    void refreshStatus()
  }, 5000)
  void refreshStatus()
  return () => {
    source.close()
    clearInterval(poll)
    clearTimeout(timer)
  }
}
