<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { get, send, download, label, time, type Schema } from '../api'
import { status, statusError, refreshStatus, revision } from '../state'
import { useAction } from '../useRequest'
const form = reactive<Schema['SeasonCreate']>({ display_name: '', server_key: '', season_key: '' })
const { busy, error, message, run } = useAction()
const seasons = ref<Schema['SeasonList']['items']>([])
const preview = ref<Schema['ClosePreview'] | null>(null)
const confirmation = ref('')
type CleanupProgress = {
  current_step: string
  completed_steps: number
  total_steps: number
  percent: number
  detail?: string
}
const cleanupProgress = computed<CleanupProgress | null>(() => {
  const value = status.value?.season?.cleanup?.progress
  if (!value || typeof value !== 'object') return null
  const raw = value as Record<string, unknown>
  const completed = Number(raw.completed_steps)
  const total = Number(raw.total_steps)
  const percent = Number(raw.percent)
  if (!Number.isFinite(completed) || !Number.isFinite(total) || !Number.isFinite(percent)) {
    return null
  }
  return {
    current_step: typeof raw.current_step === 'string' ? raw.current_step : 'unknown',
    completed_steps: completed,
    total_steps: total,
    percent: Math.min(Math.max(percent, 0), 100),
    detail: typeof raw.detail === 'string' ? raw.detail : undefined,
  }
})
const cleanupStepLabels: Record<string, string> = {
  artifacts: '受管文件',
  battles: '战报及快照',
  sieges: '攻城',
  rosters: '名单',
  team_observations: '队伍截图',
  player_teams: '主力队伍',
  source_messages: '来源消息',
  capture_sessions: '采集会话',
  managed_artifacts: '清理记录',
  done: '已完成',
  failed: '清理失败',
}
const counts: Record<string, string> = {
  battles: '战报（含阵容、战法、统计快照）',
  source_messages: '来源消息（含原始载荷及诊断）',
  siege_events: '攻城事件（含参与记录）',
  artifacts: '受管文件（临时导出等）',
  capture_sessions: '采集会话',
  roster_snapshots: '名单快照（含成员）',
  team_observations: '队伍截图记录',
}
watch(
  () => status.value?.season?.id,
  () => {
    preview.value = null
    confirmation.value = ''
  },
)
async function loadSeasons() {
  try {
    seasons.value = (await get<Schema['SeasonList']>('/seasons')).items
  } catch {
    // 列表加载失败时保留旧数据，错误经全局状态提示。
  }
}
onMounted(() => {
  void loadSeasons()
})
watch(revision, () => void loadSeasons())
function create() {
  return run(async () => {
    await send('/seasons', {
      display_name: form.display_name,
      server_key: form.server_key || null,
      season_key: form.season_key || null,
    })
    message.value = '赛季已创建。'
    form.display_name = ''
    await refreshStatus()
    await loadSeasons()
  })
}
function selectSeason(id: string) {
  return run(async () => {
    await send(`/seasons/${id}/select`, null)
    message.value = '已切换当前赛季。'
    preview.value = null
    confirmation.value = ''
    await refreshStatus()
    await loadSeasons()
  })
}
async function inspect(id: string) {
  preview.value = null
  confirmation.value = ''
  preview.value = await get<Schema['ClosePreview']>(`/seasons/${id}/cleanup-preview`)
}
function close() {
  return run(async () => {
    if (!preview.value || confirmation.value !== preview.value.season_id)
      throw new Error('确认内容已失效，请重新预览')
    const result = await send<Schema['CloseResult']>(`/seasons/${preview.value.season_id}/close`, {
      confirm: true,
      delete_raw_messages: true,
      delete_managed_artifacts: true,
    })
    message.value = `清理任务 ${result.cleanup_task_id} 已受理，请等待状态变为清理完成；失败可重试。`
    preview.value = null
    confirmation.value = ''
    await refreshStatus()
    await loadSeasons()
  })
}
</script>
<template>
  <section>
    <h2>当前赛季</h2>
    <button @click="refreshStatus">刷新赛季状态</button
    ><template v-if="status?.season"
      ><dl>
        <dt>编号</dt>
        <dd>S{{ status.season.seq }}</dd>
        <dt>名称 / 内部 ID</dt>
        <dd>{{ status.season.display_name }} / {{ status.season.id }}</dd>
        <dt>区服 / 赛季标识</dt>
        <dd>{{ status.season.server_key ?? '未知' }} / {{ status.season.season_key ?? '未知' }}</dd>
        <dt>状态</dt>
        <dd>{{ label(status.season.status) }}</dd>
        <dt>创建时间</dt>
        <dd>{{ time(status.season.created_at) }}</dd>
      </dl>
      <p v-if="status.season.cleanup" class="notice">清理任务状态（失败保留重试信息）：</p>
      <div v-if="cleanupProgress" class="progress" role="status">
        <div class="progress-header">
          <strong>删除进度：{{ cleanupProgress.percent }}%</strong>
          <span>
            {{ cleanupStepLabels[cleanupProgress.current_step] ?? cleanupProgress.current_step }}
            <template v-if="cleanupProgress.detail">（{{ cleanupProgress.detail }}）</template>
          </span>
        </div>
        <div
          class="progress-track"
          role="progressbar"
          aria-valuemin="0"
          aria-valuemax="100"
          :aria-valuenow="cleanupProgress.percent"
        >
          <div class="progress-bar" :style="{ width: `${cleanupProgress.percent}%` }"></div>
        </div>
      </div>
      <pre v-else-if="status.season.cleanup">{{
        JSON.stringify(status.season.cleanup, null, 2)
      }}</pre>
      <div class="actions">
        <button :disabled="busy" @click="run(() => download('battles'))">
          导出当前赛季战报 Excel</button
        ><button :disabled="busy" @click="run(() => download('sieges'))">
          导出当前赛季攻城 Excel
        </button>
      </div>
    </template>
    <p v-else>
      {{
        status?.season_status === 'available'
          ? '尚无选中赛季，请在下方创建或从列表中切换。'
          : '赛季暂不可查询，请先检查数据库与迁移状态。'
      }}
    </p>
  </section>
  <section v-if="status?.season_status === 'available'">
    <h2>赛季列表</h2>
    <p class="notice">所有页面仅检索选中的当前赛季；不同赛季数据互相隔离，不可跨赛季检索。</p>
    <table v-if="seasons.length">
      <thead>
        <tr>
          <th>编号</th>
          <th>名称</th>
          <th>区服 / 赛季标识</th>
          <th>状态</th>
          <th>创建时间</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in seasons" :key="item.id">
          <td>S{{ item.seq }}{{ item.is_current ? '（当前）' : '' }}</td>
          <td>{{ item.display_name }}</td>
          <td>{{ item.server_key ?? '未知' }} / {{ item.season_key ?? '未知' }}</td>
          <td>{{ label(item.status) }}</td>
          <td>{{ time(item.created_at) }}</td>
          <td>
            <button
              :disabled="busy || item.is_current || item.status !== 'active'"
              @click="selectSeason(item.id)"
            >
              设为当前
            </button>
            <button :disabled="busy || item.status === 'closed'" @click="inspect(item.id)">
              {{ item.status === 'cleanup_failed' ? '重试清理预览' : '预览清理' }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
    <p v-else>暂无赛季，请先创建。</p>
  </section>
  <section v-if="status?.season_status === 'available'">
    <h2>添加赛季</h2>
    <form class="filters" @submit.prevent="create">
      <label>显示名称<input v-model="form.display_name" required maxlength="128" /></label
      ><label>区服标识（未知可留空）<input v-model="form.server_key" maxlength="64" /></label
      ><label>赛季标识（未知可留空）<input v-model="form.season_key" maxlength="64" /></label
      ><button :disabled="busy">创建赛季</button>
    </form>
  </section>
  <section v-if="preview">
    <h2>结束赛季与清理 · S{{ seasons.find((s) => s.id === preview?.season_id)?.seq ?? '?' }}</h2>
    <p>
      将停止该赛季采集，删除其战报及快照、队伍截图记录、来源消息、攻城、名单、诊断、采集会话和受管文件。公共资料映射保留；用户另存文件、系统备份及共享
      MySQL 日志不受应用控制。
    </p>
    <p class="notice">以下为预览时的数量，采集继续时可能变化。结束后不可通过应用恢复。</p>
    <table>
      <thead>
        <tr>
          <th>删除范围</th>
          <th>数量</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(count, key) in preview.estimated_counts" :key="key">
          <td>{{ counts[key] ?? key }}</td>
          <td>{{ count }}</td>
        </tr>
      </tbody>
    </table>
    <form class="filters" @submit.prevent="close">
      <label
        >输入赛季内部 ID「{{ preview.season_id }}」确认<input
          v-model="confirmation"
          autocomplete="off"
          required /></label
      ><button
        class="danger"
        :disabled="busy || confirmation !== preview.season_id || !!statusError"
      >
        确认结束并删除</button
      ><button type="button" @click="preview = null">取消</button>
    </form>
  </section>
  <p v-if="error" class="error" role="alert">{{ error }}</p>
  <p v-if="message" class="success" role="status">{{ message }}</p>
</template>
