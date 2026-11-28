<script setup lang="ts">
import { computed, ref } from 'vue'
import { get, send, label, time, show, type Schema } from '../api'
import { status, statusError, refreshStatus } from '../state'
import { useAction } from '../useRequest'
const { busy, error, message, run } = useAction()
const interfaces = ref<Schema['Interfaces'] | null>(null)
const source = ref<'realtime' | 'offline'>('realtime')
const network = ref('')
const input = ref('')
const filter = ref('')
const captureFilter = ref('')
const mumu = ref<Schema['MumuConnections'] | null>(null)
const probe = ref<Schema['MumuProbeResult'] | null>(null)
const probing = ref(false)
const retention = ref(60)
function loadInterfaces() {
  return run(async () => {
    interfaces.value = await get<Schema['Interfaces']>('/capture/interfaces')
  })
}
function loadMumu() {
  return run(async () => {
    // 先清空旧候选；查询失败不能继续展示为当前连接。
    mumu.value = null
    mumu.value = await get<Schema['MumuConnections']>('/capture/mumu-connections')
  })
}
async function identifyConnection() {
  if (!network.value) throw new Error('请先列举并选择网卡')
  probing.value = true
  try {
    probe.value = await send<Schema['MumuProbeResult']>('/capture/mumu-probe', {
      interface_name: network.value,
      duration: 20,
    })
    try {
      mumu.value = await get<Schema['MumuConnections']>('/capture/mumu-connections')
    } catch {
      // 候选列表刷新失败不影响探测结果展示。
    }
  } finally {
    probing.value = false
  }
  return probe.value
}
function probeMumu() {
  return run(async () => {
    const result = await identifyConnection()
    const winner = result.candidates.find(
      (candidate) => candidate.capture_filter === result.recommended_capture_filter,
    )
    if (result.recommended_capture_filter) captureFilter.value = result.recommended_capture_filter
    message.value = winner
      ? `已识别 ${winner.remote_address}:${winner.remote_port}（${label(winner.confidence)}置信度）${
          result.recommended_capture_filter ? '，已填入采集过滤。' : ''
        }`
      : result.explanation
  })
}
function probeStats(item: Schema['MumuConnection']) {
  const found = probe.value?.candidates.find(
    (candidate) => candidate.capture_filter === item.capture_filter,
  )
  if (!found?.packet_count) return ''
  const hits = found.zlib_strong_hits ? ` · zlib 强命中 ${found.zlib_strong_hits}` : ''
  return ` · 包 ${found.packet_count}${hits}`
}
const staleCapture = computed(() => {
  const capture = status.value?.capture
  if (!capture || capture.status !== 'running' || capture.packet_count) return false
  if (!capture.started_at) return false
  return Date.now() - new Date(capture.started_at).getTime() > 15000
})
const midstreamFailure = computed(() => {
  const capture = status.value?.capture
  const parser = status.value?.parser
  if (!capture || !parser || capture.status !== 'running') return false
  if (source.value !== 'realtime') return false
  return (
    parser.parsed_message_count === 0 &&
    parser.error_message_count > 0 &&
    capture.last_pipeline_error === 'midstream_connection'
  )
})
function start() {
  return run(async () => {
    if (!status.value?.season) throw new Error('请先创建当前赛季')
    if (source.value === 'realtime' && !captureFilter.value.trim()) {
      // 一键路径：仅协议特征强命中才自动开始；弱推荐只填入，等用户确认。
      const result = await identifyConnection()
      if (!result.recommended_capture_filter) throw new Error(result.explanation)
      captureFilter.value = result.recommended_capture_filter
      if (result.outcome === 'traffic_only') {
        throw new Error(
          '探测期间未见游戏协议特征（可能探测时未操作游戏），已按流量推荐并填入采集过滤。建议先在游戏内操作一下再点「启动」以获得可靠识别，确认该连接正确也可直接再点一次「启动」。',
        )
      }
    }
    const body: Schema['CaptureStart'] = {
      season_id: status.value.season.id,
      source_type: source.value,
      connection_filter: {
        ...(filter.value.trim() ? { display_filter: filter.value.trim() } : {}),
        ...(source.value === 'realtime' && captureFilter.value.trim()
          ? { capture_filter: captureFilter.value.trim() }
          : {}),
      },
      raw_retention_minutes: retention.value,
      ...(source.value === 'realtime'
        ? { interface_name: network.value }
        : { input_ref: input.value }),
    }
    const result = await send<Schema['CaptureStarted']>('/capture/start', body)
    message.value = `会话 ${result.session_id} 已接受启动，请核对后续运行状态。`
    await refreshStatus()
  })
}
function stop() {
  return run(async () => {
    if (!status.value?.capture.session_id) throw new Error('没有可停止的采集会话')
    await send('/capture/stop', { session_id: status.value.capture.session_id })
    message.value = '已停止采集。'
    await refreshStatus()
  })
}
</script>
<template>
  <section>
    <div class="actions">
      <h2>运行概览</h2>
      <button @click="refreshStatus">刷新状态</button>
    </div>
    <p v-if="!status && !statusError">正在读取后端状态…</p>
    <template v-if="status"
      ><p>服务：{{ label(status.service.status) }} · 版本 {{ status.service.version }}</p>
      <table>
        <thead>
          <tr>
            <th>依赖</th>
            <th>状态</th>
            <th>版本 / 原因</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(dep, name) in status.dependencies" :key="name">
            <td>
              {{ { database: 'MySQL', schema: '数据库迁移', tshark: 'TShark' }[name] ?? name }}
            </td>
            <td>{{ label(dep.status) }}</td>
            <td>{{ dep.version ?? dep.reason ?? '检查通过' }}</td>
          </tr>
        </tbody>
      </table>
      <dl>
        <dt>采集状态</dt>
        <dd>{{ label(status.capture.status) }} · {{ label(status.capture.pipeline_status) }}</dd>
        <dt>会话 ID</dt>
        <dd>{{ show(status.capture.session_id) }}</dd>
        <dt>已处理包数</dt>
        <dd>{{ status.capture.packet_count }}</dd>
        <dt>丢包数 / 重组缺口</dt>
        <dd>{{ show(status.capture.dropped_packet_count) }} / {{ status.capture.gap_count }}</dd>
        <dt>最近收到包</dt>
        <dd>{{ time(status.capture.last_packet_at) }}</dd>
        <dt>最近成功消息</dt>
        <dd>{{ time(status.capture.last_message_at) }}</dd>
        <dt>解析成功 / 部分 / 错误 / 未知</dt>
        <dd>
          {{ status.parser.parsed_message_count }} / {{ status.parser.partial_message_count }} /
          {{ status.parser.error_message_count }} / {{ status.parser.unknown_message_count }}
        </dd>
        <dt>解析器版本</dt>
        <dd>{{ show(status.parser.version) }}</dd>
        <dt>最近诊断</dt>
        <dd>
          {{ status.capture.last_pipeline_error ?? status.capture.last_error ?? '未报告异常' }}
        </dd>
        <dt>本次会话的采集过滤 / 显示筛选</dt>
        <dd>
          {{ status.capture.capture_filter ?? '未限定' }} /
          {{ status.capture.display_filter ?? '未限定' }}
        </dd>
      </dl>
    </template>
  </section>
  <section>
    <h2>采集与离线回放</h2>
    <p>先在「赛季管理」创建赛季。实时采集启动后，请自行正常重连游戏以捕获握手，再打开战报。</p>
    <form @submit.prevent="start">
      <fieldset :disabled="busy">
        <div class="filters">
          <label
            >输入方式<select v-model="source">
              <option value="realtime">实时网卡</option>
              <option value="offline">离线 pcap / pcapng</option>
            </select></label
          >
          <template v-if="source === 'realtime'"
            ><label class="wide"
              >网卡<select v-model="network" required>
                <option value="" disabled>请先列举并选择网卡</option>
                <option v-for="item in interfaces?.items" :key="item.name" :value="item.name">
                  {{ item.display_name }}（{{ item.name }}）
                </option>
              </select></label
            ><button type="button" @click="loadInterfaces">列举网卡</button></template
          >
          <label v-else class="wide"
            >受控数据目录中的相对文件路径<input
              v-model="input"
              required
              placeholder="sample.pcapng"
          /></label>
          <label class="wide"
            >TShark 显示筛选（可留空）<input
              v-model="filter"
              maxlength="2048"
              placeholder="tcp" /></label
          ><label
            >原始消息保留（分钟）<input
              v-model.number="retention"
              type="number"
              min="0"
              max="1440"
              required
          /></label>
        </div>
        <template v-if="source === 'realtime'">
          <div class="actions">
            <button type="button" :disabled="!network || probing" @click="probeMumu">
              自动识别游戏连接
            </button>
            <button type="button" @click="loadMumu">查找 MuMu 连接</button>
            <span v-if="mumu">查询于 {{ time(mumu.sampled_at) }}</span>
          </div>
          <p v-if="probing" class="notice" role="status">
            正在自动识别游戏连接（约 20 秒）… 请切到游戏窗口点开战报，产生协议特征
          </p>
          <p v-if="mumu && !mumu.items.length" class="notice">
            {{
              mumu.processes.length
                ? '找到模拟器进程，但未发现可用的外部 TCP 连接。'
                : '未发现 MuMu/Nemu 候选进程。'
            }}
            请先正常打开游戏，再重新查询；也可手动填写已核对的过滤条件。
          </p>
          <label v-if="mumu?.items.length" class="wide">
            MuMu 候选服务端（游戏来源待核对）
            <select v-model="captureFilter">
              <option value="">留空则启动采集时自动识别</option>
              <option
                v-for="item in mumu.items"
                :key="`${item.process_id}-${item.local_address}-${item.local_port}-${item.remote_address}-${item.remote_port}`"
                :value="item.capture_filter"
              >
                {{ item.process_name }} · PID {{ item.process_id }} · {{ item.local_address }}:{{
                  item.local_port
                }}
                → {{ item.remote_address }}:{{ item.remote_port }}{{ probeStats(item) }}
              </option>
            </select>
          </label>
          <label class="wide"
            >采集过滤（BPF）<input
              v-model="captureFilter"
              maxlength="2048"
              placeholder="留空则启动时自动识别；也可选择候选或手动输入"
          /></label>
          <p class="muted">
            采集过滤在收包阶段生效；显示筛选只过滤输出。请保留双向握手及全部 TCP
            段，勿使用仅载荷筛选。
          </p>
          <p v-if="!captureFilter.trim() && !probing" class="notice">
            未填写过滤条件时，点「启动」会先自动试探单识别游戏连接（约 20
            秒），识别失败再回退手动选择。
          </p>
          <p v-if="probe" class="muted">{{ probe.explanation }}</p>
          <p v-if="probe?.candidates_truncated" class="notice">
            候选端点过多，探测仅覆盖前 {{ probe?.candidates.length }} 个端点。
          </p>
          <p v-if="mumu" class="muted">{{ mumu.explanation }}</p>
          <p v-if="mumu?.truncated" class="notice">候选数量超过上限，本次仅显示部分连接。</p>
        </template>
        <p v-if="interfaces" class="muted">{{ interfaces.explanation }}</p>
        <p v-if="source === 'offline'" class="muted">
          请先将文件放入 STZB_DATA_DIR（默认 .local/data），不支持任意本机路径。
        </p>
        <div class="actions">
          <button
            :disabled="
              status?.season?.status !== 'active' ||
              status?.capture.status === 'running' ||
              status?.capture.status === 'starting' ||
              !!statusError
            "
          >
            启动</button
          ><button
            type="button"
            :disabled="
              !status?.capture.session_id ||
              !['running', 'starting', 'error'].includes(status.capture.status)
            "
            @click="stop"
          >
            停止
          </button>
        </div>
      </fieldset>
    </form>
    <p v-if="midstreamFailure" class="notice" role="status">
      采集已收到数据包但全部解析失败（midstream_connection）：启动采集时游戏连接已存在，未捕获到 TCP
      握手，无法确认消息方向。请在游戏里退出重新登录或直接重启模拟器——保持采集运行，重连成功后打开战报即可解析出队伍组成。
    </p>
    <p v-if="staleCapture" class="notice" role="status">
      采集已运行超过 15
      秒但未收到任何数据包，所选连接可能已失效。请停止后重新自动识别，或手动核对候选连接。
    </p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="message" class="success" role="status">{{ message }}</p>
  </section>
</template>
