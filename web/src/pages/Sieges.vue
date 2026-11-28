<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { get, download, label, time, show, type Schema, type Query } from '../api'
import { useRequest, useAction } from '../useRequest'
import RequestState from '../components/RequestState.vue'
import Pager from '../components/Pager.vue'
import { revision } from '../state'
const filters = reactive({ city_ref: '', city_name: '', event_status: '', coverage_status: '' })
let applied: Query = {}
const page = ref(1)
const list = useRequest(() => get<Schema['SiegePage']>('/sieges', { ...applied, page: page.value }))
const detail = ref<Schema['SiegeDetail'] | null>(null)
const attendance = ref<Schema['AttendanceView'] | null>(null)
const roster = ref('')
const alliance = ref('')
const selectedId = ref('')
let attendanceApplied: Query = {}
const rankFilters = reactive({ dimension: 'player', metric: 'observed_event_count' })
let rankApplied: Query = { ...rankFilters }
const ranking = useRequest(() => get<Schema['RankingPage']>('/rankings', rankApplied))
const { busy, error, run } = useAction()
function search() {
  applied = { ...filters }
  page.value = 1
  void list.reload()
}
function turn(value: number) {
  page.value = value
  void list.reload()
}
function open(id: string) {
  return run(async () => {
    detail.value = null
    attendance.value = null
    selectedId.value = id
    detail.value = await get<Schema['SiegeDetail']>(`/sieges/${id}`)
  })
}
function attendanceQuery() {
  return { roster_snapshot_id: roster.value, alliance_ref: alliance.value }
}
function loadAttendance() {
  return run(async () => {
    attendanceApplied = attendanceQuery()
    attendance.value = null
    attendance.value = await get<Schema['AttendanceView']>(
      `/sieges/${selectedId.value}/attendance`,
      attendanceApplied,
    )
  })
}
function exportData(kind: string) {
  return run(() =>
    download(
      kind,
      kind === 'attendance'
        ? {
            siege_id: selectedId.value,
            ...(attendance.value ? attendanceApplied : attendanceQuery()),
          }
        : kind === 'rankings'
          ? rankApplied
          : applied,
    ),
  )
}
function queryRanking() {
  rankApplied = { ...rankFilters }
  void ranking.reload()
}
watch(revision, () => {
  if (!selectedId.value) return
  void run(async () => {
    detail.value = await get<Schema['SiegeDetail']>(`/sieges/${selectedId.value}`)
    if (attendance.value) {
      attendance.value = await get<Schema['AttendanceView']>(
        `/sieges/${selectedId.value}/attendance`,
        attendanceApplied,
      )
    }
  })
})
</script>
<template>
  <section>
    <h2>攻城观察</h2>
    <p class="notice">
      攻城协议与名单仍待真实样本核对，当前只校验观察记录接口。未收到记录不代表无人参战。
    </p>
    <form class="filters" @submit.prevent="search">
      <label>城池 ID<input v-model="filters.city_ref" /></label
      ><label>城池名称<input v-model="filters.city_name" /></label
      ><label
        >事件状态<select v-model="filters.event_status">
          <option value="">全部</option>
          <option v-for="item in ['observed', 'partial', 'conflict']" :key="item" :value="item">
            {{ label(item) }}
          </option>
        </select></label
      ><label
        >覆盖状态<select v-model="filters.coverage_status">
          <option value="">全部</option>
          <option v-for="item in ['unknown', 'partial', 'complete']" :key="item" :value="item">
            {{ label(item) }}
          </option>
        </select></label
      ><button :disabled="list.loading.value">查询</button
      ><button type="button" :disabled="busy" @click="exportData('sieges')">
        导出攻城观察 Excel
      </button>
    </form>
    <RequestState
      :loading="list.loading.value"
      :error="list.error.value || error"
      :empty="list.data.value?.items.length === 0"
    />
    <template v-if="list.data.value"
      ><p class="muted">
        赛季：{{
          list.data.value.season
            ? `S${list.data.value.season.seq} ${list.data.value.season.display_name}`
            : '无当前赛季'
        }}
        · 共 {{ list.data.value.total }} 条攻城事件
      </p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>事件</th>
              <th>城池</th>
              <th>状态 / 覆盖</th>
              <th>观察成员 / 队伍</th>
              <th>最近采集</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in list.data.value.items" :key="item.id">
              <td>
                <button :disabled="busy" @click="open(item.id)">{{ item.event_key }}</button>
              </td>
              <td>{{ item.city_name ?? item.city_ref ?? '未知' }}</td>
              <td>{{ label(item.event_status) }} / {{ label(item.coverage_status) }}</td>
              <td>
                {{ show(item.observed_participant_count) }} / {{ show(item.observed_team_count) }}
              </td>
              <td>{{ time(item.last_seen_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <Pager
        :page="list.data.value.page"
        :page-size="list.data.value.page_size"
        :total="list.data.value.total"
        :loading="list.loading.value"
        @change="turn"
    /></template>
    <template v-if="detail"
      ><h3>事件 {{ detail.event_key }}</h3>
      <p>{{ detail.coverage.explanation }}</p>
      <p>事件时间：{{ time(detail.event_time_utc) }}；覆盖：{{ label(detail.coverage_status) }}</p>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>观察成员</th>
              <th>同盟</th>
              <th>队伍 ID</th>
              <th>关联战报</th>
              <th>采集时间</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in detail.participations" :key="item.id">
              <td>{{ item.participant_name ?? item.participant_ref ?? '未知' }}</td>
              <td>{{ item.alliance_name ?? item.alliance_ref ?? '未知' }}</td>
              <td>{{ show(item.team_ref) }}</td>
              <td>
                <RouterLink v-if="item.battle_id" :to="`/battles/${item.battle_id}`">{{
                  item.battle_id
                }}</RouterLink
                ><span v-else>未关联</span>
              </td>
              <td>{{ time(item.observed_at) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <details>
        <summary>来源摘要</summary>
        <pre>{{ JSON.stringify(detail.sources, null, 2) }}</pre>
      </details>
      <form class="filters" @submit.prevent="loadAttendance">
        <label>名单快照 ID（可选）<input v-model="roster" pattern="[1-9][0-9]*" /></label
        ><label>同盟 ID（可选）<input v-model="alliance" /></label
        ><button :disabled="busy">查询出勤</button
        ><button type="button" :disabled="busy" @click="exportData('attendance')">
          导出出勤 Excel
        </button>
      </form>
      <template v-if="attendance"
        ><p class="notice">{{ attendance.explanation }}</p>
        <p>
          出勤率：{{
            attendance.attendance_rate_status === 'unavailable'
              ? '不可计算'
              : show(attendance.attendance_rate)
          }}
          · 名单来源 ID {{ show(attendance.roster_snapshot_id) }} · 名单采集
          {{ time(attendance.roster_captured_at) }} · 名单{{
            label(attendance.roster_completeness)
          }}
          · 事件覆盖{{ label(attendance.event_coverage) }}
        </p>
        <table>
          <thead>
            <tr>
              <th>成员</th>
              <th>出勤状态</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(member, index) in attendance.members" :key="index">
              <td>{{ member.member_name ?? member.member_ref ?? '未知' }}</td>
              <td>{{ label(member.attendance_status) }}</td>
            </tr>
          </tbody>
        </table></template
      >
    </template>
  </section>
  <section>
    <h2>排行</h2>
    <form class="filters" @submit.prevent="queryRanking">
      <label
        >维度<select v-model="rankFilters.dimension">
          <option value="player">玩家</option>
          <option value="alliance">同盟</option>
          <option value="city">城池</option>
        </select></label
      ><label
        >指标<select v-model="rankFilters.metric">
          <option value="observed_event_count">观察事件数</option>
          <option value="confirmed_team_count">确认队伍数</option>
          <option value="observed_member_count">观察成员数</option>
        </select></label
      ><button :disabled="ranking.loading.value">查询排行</button
      ><button type="button" :disabled="busy" @click="exportData('rankings')">尝试导出排行</button>
    </form>
    <RequestState :loading="ranking.loading.value" :error="ranking.error.value" /><template
      v-if="ranking.data.value"
      ><p class="notice">
        排行{{ label(ranking.data.value.status) }}：{{ ranking.data.value.reason }}
      </p>
      <p>
        赛季 ID：{{ show(ranking.data.value.scope.season_id) }} · 覆盖：{{
          label(ranking.data.value.scope.coverage_status)
        }}
        · 更新时间：{{ time(ranking.data.value.scope.updated_at) }}
      </p>
      <p>去重口径：{{ ranking.data.value.scope.deduplication }}</p></template
    >
  </section>
</template>
