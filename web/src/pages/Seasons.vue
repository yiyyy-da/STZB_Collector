<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { get, send, download, label, time, type Schema } from '../api'
import { status, statusError, refreshStatus } from '../state'
import { useAction } from '../useRequest'
const form = reactive<Schema['SeasonCreate']>({ display_name: '', server_key: '', season_key: '' })
const { busy, error, message, run } = useAction()
const preview = ref<Schema['ClosePreview'] | null>(null)
const confirmation = ref('')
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
function create() {
  return run(async () => {
    await send('/seasons', {
      display_name: form.display_name,
      server_key: form.server_key || null,
      season_key: form.season_key || null,
    })
    message.value = '赛季已创建。'
    await refreshStatus()
  })
}
function inspect() {
  return run(async () => {
    preview.value = null
    confirmation.value = ''
    if (!status.value?.season) throw new Error('当前无赛季')
    preview.value = await get<Schema['ClosePreview']>(
      `/seasons/${status.value.season.id}/cleanup-preview`,
    )
  })
}
function close() {
  return run(async () => {
    if (
      !preview.value ||
      confirmation.value !== preview.value.season_id ||
      preview.value.season_id !== status.value?.season?.id
    )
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
  })
}
</script>
<template>
  <section>
    <h2>当前赛季</h2>
    <button @click="refreshStatus">刷新赛季状态</button
    ><template v-if="status?.season"
      ><dl>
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
      <pre v-if="status.season.cleanup">{{ JSON.stringify(status.season.cleanup, null, 2) }}</pre>
    </template>
    <p v-else>
      {{
        status?.season_status === 'available'
          ? '尚无当前赛季，请创建后再采集。'
          : '赛季暂不可查询，请先检查数据库与迁移状态。'
      }}
    </p>
  </section>
  <section v-if="status?.season_status === 'available' && !status.season">
    <h2>创建赛季</h2>
    <form class="filters" @submit.prevent="create">
      <label>显示名称<input v-model="form.display_name" required maxlength="128" /></label
      ><label>区服标识（未知可留空）<input v-model="form.server_key" maxlength="64" /></label
      ><label>赛季标识（未知可留空）<input v-model="form.season_key" maxlength="64" /></label
      ><button :disabled="busy">创建赛季</button>
    </form>
  </section>
  <section v-if="status?.season">
    <h2>结束赛季与清理</h2>
    <p>
      将停止采集，删除当前赛季的战报及快照、队伍截图记录、来源消息、攻城、名单、诊断、采集会话和受管文件。公共资料映射保留；用户另存文件、系统备份及共享
      MySQL 日志不受应用控制。
    </p>
    <div class="actions">
      <button :disabled="busy" @click="run(() => download('battles'))">先导出战报 Excel</button
      ><button :disabled="busy" @click="run(() => download('sieges'))">先导出攻城 Excel</button
      ><button
        :disabled="busy || status.season.status === 'closing' || !!statusError"
        @click="inspect"
      >
        预览删除范围 / 重试准备
      </button>
    </div>
    <div v-if="preview">
      <h3>删除预览 · 赛季 ID {{ preview.season_id }}</h3>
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
          :disabled="
            busy ||
            confirmation !== preview.season_id ||
            status.season.status === 'closing' ||
            !!statusError
          "
        >
          {{
            status.season.status === 'cleanup_failed' ? '确认重试清理' : '确认结束并删除'
          }}</button
        ><button type="button" @click="preview = null">取消</button>
      </form>
    </div>
  </section>
  <p v-if="error" class="error" role="alert">{{ error }}</p>
  <p v-if="message" class="success" role="status">{{ message }}</p>
</template>
