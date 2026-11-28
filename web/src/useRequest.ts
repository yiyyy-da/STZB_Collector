import { onScopeDispose, ref, shallowRef, watch } from 'vue'
import { revision } from './state'

export function useRequest<T>(load: () => Promise<T>) {
  const data = shallowRef<T | null>(null)
  const loading = ref(false)
  const error = ref('')
  let sequence = 0
  let disposed = false
  let inFlight = false
  let queued = false
  async function reload() {
    const current = ++sequence
    if (inFlight) {
      queued = true
      return
    }
    inFlight = true
    loading.value = true
    try {
      const value = await load()
      if (!disposed && current === sequence) {
        data.value = value
        error.value = ''
      }
    } catch (err) {
      if (!disposed && current === sequence) error.value = String(err)
    } finally {
      inFlight = false
      if (!disposed && queued) {
        queued = false
        void reload()
      } else if (!disposed) {
        loading.value = false
      }
    }
  }
  watch(revision, reload, { immediate: true })
  onScopeDispose(() => {
    disposed = true
  })
  return { data, loading, error, reload }
}

export function useAction() {
  const busy = ref(false)
  const error = ref('')
  const message = ref('')
  async function run(action: () => Promise<void>) {
    if (busy.value) return
    busy.value = true
    error.value = ''
    message.value = ''
    try {
      await action()
    } catch (err) {
      error.value = String(err)
    } finally {
      busy.value = false
    }
  }
  return { busy, error, message, run }
}
