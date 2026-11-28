import type { components } from './api-schema'

export type Schema = components['schemas']
export type Season = Schema['SeasonView']
export type Status = Omit<Schema['StatusResponse'], 'season'> & { season: Season | null }
export type Query = Record<string, string | number | null | undefined>

export function queryString(query: Query = {}) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value !== '' && value !== null && value !== undefined) params.set(key, String(value))
  }
  return params.size ? `?${params}` : ''
}

async function response(path: string, init?: RequestInit) {
  let result: Response
  try {
    result = await fetch(`/api${path}`, {
      ...init,
      signal: AbortSignal.timeout(30000),
      headers: { 'Content-Type': 'application/json', ...init?.headers },
    })
  } catch {
    throw new Error('连接失败或请求超时，请检查后端是否运行；写入结果请刷新后核对。')
  }
  if (!result.ok) {
    const body = (await result.json().catch(() => null)) as Schema['ErrorResponse'] | null
    const error = body?.error
    throw new Error(
      error
        ? `${error.message}（${error.code}；请求 ID：${error.request_id}）`
        : `请求失败（HTTP ${result.status}）`,
    )
  }
  return result
}

export async function get<T>(path: string, query?: Query): Promise<T> {
  return (await response(path + queryString(query))).json() as Promise<T>
}
export async function send<T>(path: string, body: unknown, method = 'POST'): Promise<T> {
  return (await response(path, { method, body: JSON.stringify(body) })).json() as Promise<T>
}
export async function previewScreenshot(image: Blob): Promise<Schema['ScreenshotPreview']> {
  const result = await response('/screenshots/preview', {
    method: 'POST',
    body: image,
    headers: { 'Content-Type': image.type },
  })
  return (await result.json()) as Schema['ScreenshotPreview']
}
export async function download(kind: string, query?: Query) {
  const result = await response(`/exports/${kind}${queryString(query)}`)
  const url = URL.createObjectURL(await result.blob())
  const link = document.createElement('a')
  link.href = url
  link.download = `stzb-${kind}.xlsx`
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
export function time(value: string | null | undefined) {
  return value ? new Date(value).toLocaleString('zh-CN', { hour12: false }) : '未知 / 未采集'
}
export function show(value: string | number | null | undefined) {
  return value ?? '未知'
}
const labels: Record<string, string> = {
  ready: '可用',
  degraded: '依赖不齐',
  not_configured: '未配置',
  unavailable: '不可用',
  incompatible: '版本不兼容',
  starting: '启动中',
  running: '运行中',
  stopped: '已停止',
  error: '异常',
  active: '进行中',
  closing: '清理中',
  closed: '清理完成',
  cleanup_failed: '清理失败',
  configuration_only: '仅配置（缺详情）',
  detail_only: '仅详情（缺配置）',
  complete: '完整',
  conflict: '冲突',
  verified: '已核实',
  unverified: '待核实',
  confirmed: '已确认',
  unknown: '未知',
  partial: '部分数据',
  observed: '观察记录',
  configured: '已配置',
  confirmed_empty: '已确认空槽',
  deprecated: '已停用',
  present: '已确认参战',
  absent: '缺勤',
  hero: '武将',
  skill: '战法',
  other: '其他',
  parsed: '已解析',
  captured: '已采集',
  decoded: '已解码',
  ignored: '已忽略',
  packet_count_only: '尚未收到完整应用帧',
  protocol_decoding: '已进入协议解码（不代表业务解析成功）',
  high: '高',
  medium: '中',
  low: '低',
}
export function label(value: string | null | undefined) {
  return value ? (labels[value] ?? value) : '未知'
}
