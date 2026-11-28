<script setup lang="ts">
import { onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { previewScreenshot, type Schema } from '../api'

const props = defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{
  screenshot: [result: Schema['ScreenshotPreview'] | null]
  line: [text: string]
}>()
const url = ref('')
const image = shallowRef<HTMLImageElement>()
const lines = shallowRef<string[] | null>(null)
const originalLines = shallowRef<string[] | null>(null)
const busy = ref(false)
const error = ref('')
type Point = { x: number; y: number }
const start = ref<Point>()
const end = ref<Point>()
let dragging = false
let disposed = false
let hasPreview = false

function canvasImage(canvas: HTMLCanvasElement) {
  return new Promise<Blob>((resolve, reject) => {
    canvas.toBlob((imageBlob) => {
      if (imageBlob) resolve(imageBlob)
      else reject(new Error('无法读取截图'))
    }, 'image/png')
  })
}

async function recognize(read: () => Promise<Blob>, original: boolean) {
  if (busy.value || props.disabled) return
  busy.value = true
  error.value = ''
  try {
    const blob = await read()
    if (!['image/png', 'image/jpeg'].includes(blob.type)) throw new Error('请选择 PNG 或 JPEG 图片')
    if (blob.size > 8 * 1024 * 1024) throw new Error('截图超过 8 MB，请裁剪后重试')
    if (disposed) return
    if (original) {
      emit('screenshot', null)
      hasPreview = false
      originalLines.value = null
      if (url.value) URL.revokeObjectURL(url.value)
      url.value = URL.createObjectURL(blob)
      start.value = end.value = undefined
    }
    lines.value = null
    const result = await previewScreenshot(blob)
    if (disposed) return
    lines.value = result.lines
    if (original) originalLines.value = result.lines
    if (!hasPreview) {
      hasPreview = true
      emit('screenshot', result)
    }
  } catch (err) {
    error.value = String(err)
  } finally {
    busy.value = false
  }
}

function selectFile(event: Event) {
  const input = event.currentTarget as HTMLInputElement
  const file = input.files?.[0]
  if (file) void recognize(async () => file, true)
  input.value = ''
}

function paste(event: ClipboardEvent) {
  if (busy.value || props.disabled) return
  const file = Array.from(event.clipboardData?.files ?? []).find((item) =>
    item.type.startsWith('image/'),
  )
  if (file) {
    event.preventDefault()
    void recognize(async () => file, true)
  }
}

function captureWindow() {
  return recognize(async () => {
    if (!navigator.mediaDevices?.getDisplayMedia) throw new Error('请粘贴或选择截图文件')
    const stream = await navigator.mediaDevices.getDisplayMedia({
      audio: false,
      video: { displaySurface: 'window' },
    })
    const video = document.createElement('video')
    video.muted = true
    try {
      if (stream.getVideoTracks()[0]?.getSettings().displaySurface !== 'window')
        throw new Error('请选择 MuMu 窗口')
      video.srcObject = stream
      await new Promise<void>((resolve, reject) => {
        const timer = window.setTimeout(() => reject(new Error('未收到窗口画面')), 3000)
        void video.play().then(
          () => {
            video.requestVideoFrameCallback(() => {
              window.clearTimeout(timer)
              resolve()
            })
          },
          (err: unknown) => {
            window.clearTimeout(timer)
            reject(err)
          },
        )
      })
      const canvas = document.createElement('canvas')
      const scale = Math.min(1, 2304 / Math.max(video.videoWidth, video.videoHeight))
      canvas.width = Math.round(video.videoWidth * scale)
      canvas.height = Math.round(video.videoHeight * scale)
      canvas.getContext('2d')!.drawImage(video, 0, 0, canvas.width, canvas.height)
      return await canvasImage(canvas)
    } finally {
      for (const track of stream.getTracks()) track.stop()
      video.srcObject = null
    }
  }, true)
}

function point(event: PointerEvent): Point {
  const bounds = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const clamp = (n: number) => Math.max(0, Math.min(1, n))
  return {
    x: clamp((event.clientX - bounds.left) / bounds.width),
    y: clamp((event.clientY - bounds.top) / bounds.height),
  }
}

function begin(event: PointerEvent) {
  if (busy.value || props.disabled || event.button !== 0) return
  ;(event.currentTarget as HTMLElement).setPointerCapture(event.pointerId)
  dragging = true
  start.value = end.value = point(event)
}

function move(event: PointerEvent) {
  if (dragging) end.value = point(event)
}

function crop() {
  const source = image.value
  const a = start.value
  const b = end.value
  if (!source || !a || !b) return
  const x = Math.floor(Math.min(a.x, b.x) * source.naturalWidth)
  const y = Math.floor(Math.min(a.y, b.y) * source.naturalHeight)
  const width = Math.round(Math.abs(a.x - b.x) * source.naturalWidth)
  const height = Math.round(Math.abs(a.y - b.y) * source.naturalHeight)
  if (width < 8 || height < 8) {
    error.value = '请框选一块包含文字的区域'
    return
  }
  void recognize(() => {
    const canvas = document.createElement('canvas')
    const padding = 12
    const scale = Math.min(2, (4096 - padding * 2) / Math.max(width, height))
    const outputWidth = Math.floor(width * scale)
    const outputHeight = Math.floor(height * scale)
    canvas.width = outputWidth + padding * 2
    canvas.height = outputHeight + padding * 2
    const context = canvas.getContext('2d')!
    context.fillStyle = '#fff'
    context.fillRect(0, 0, canvas.width, canvas.height)
    context.drawImage(source, x, y, width, height, padding, padding, outputWidth, outputHeight)
    return canvasImage(canvas)
  }, false)
}

onMounted(() => window.addEventListener('paste', paste))
onUnmounted(() => {
  disposed = true
  window.removeEventListener('paste', paste)
  if (url.value) URL.revokeObjectURL(url.value)
})
</script>

<template>
  <div>
    <div class="actions">
      <button type="button" :disabled="busy || disabled" @click="captureWindow">
        截取 MuMu 窗口
      </button>
      <label
        >选择截图
        <input
          type="file"
          accept="image/png,image/jpeg"
          :disabled="busy || disabled"
          @change="selectFile"
      /></label>
    </div>
    <p>也可以按 Ctrl+V 粘贴截图。小字看不清时，在预览图上拖动框选后再识别。</p>
    <div
      v-if="url"
      class="preview-image"
      @pointerdown="begin"
      @pointermove="move"
      @pointerup="dragging = false"
      @pointercancel="dragging = false"
    >
      <img ref="image" :src="url" alt="待核对的截图" draggable="false" />
      <div
        v-if="start && end"
        class="selection"
        :style="{
          left: Math.min(start.x, end.x) * 100 + '%',
          top: Math.min(start.y, end.y) * 100 + '%',
          width: Math.abs(start.x - end.x) * 100 + '%',
          height: Math.abs(start.y - end.y) * 100 + '%',
        }"
      />
    </div>
    <div v-if="start && end" class="actions">
      <button type="button" :disabled="busy || disabled" @click="crop">识别框选区域</button>
      <button
        v-if="originalLines && lines !== originalLines"
        type="button"
        :disabled="busy || disabled"
        @click="lines = originalLines"
      >
        显示整图结果
      </button>
    </div>
    <p v-if="busy" role="status">正在读取并识别截图…</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <template v-if="lines?.length">
      <p>先选下方表单字段，再点击识别结果填入。保存前可以修改。</p>
      <div class="actions" aria-label="识别结果">
        <button
          v-for="(line, index) in lines"
          :key="index"
          type="button"
          :disabled="disabled"
          @click="emit('line', line)"
        >
          {{ line }}
        </button>
      </div>
    </template>
    <p v-else-if="lines" role="status">没有识别到文字，可以框选后重试或手动填写。</p>
  </div>
</template>

<style scoped>
.preview-image {
  position: relative;
  width: fit-content;
  max-width: 100%;
  touch-action: none;
  user-select: none;
  cursor: crosshair;
}
.preview-image img {
  display: block;
  max-width: 100%;
  max-height: 65vh;
}
.selection {
  position: absolute;
  border: 2px solid #36a2ff;
  background: rgb(54 162 255 / 18%);
  pointer-events: none;
}
</style>
