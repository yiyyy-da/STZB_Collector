<script setup lang="ts">
import { reactive } from 'vue'
import { get, download, label, time, type Schema, type Query } from '../api'
import { useRequest, useAction } from '../useRequest'
import RequestState from '../components/RequestState.vue'
import Pager from '../components/Pager.vue'
import TeamConfiguration from '../components/TeamConfiguration.vue'
const filters = reactive({
  battle_key: '',
  hero_ref: '',
  skill_ref: '',
  configuration_status: '',
  identity_status: '',
  has_npc: '',
  captured_from: '',
  captured_to: '',
  sort_by: 'last_seen_at',
  sort_order: 'desc',
  page_size: 20,
})
let applied: Query = { page_size: 20, sort_by: 'last_seen_at', sort_order: 'desc' }
const page = reactive({ value: 1 })
const { data, loading, error, reload } = useRequest(() =>
  get<Schema['Page_BattleSummary_']>('/battles', { ...applied, page: page.value }),
)
const action = useAction()
function search() {
  applied = {
    ...filters,
    captured_from: filters.captured_from ? new Date(filters.captured_from).toISOString() : '',
    captured_to: filters.captured_to ? new Date(filters.captured_to).toISOString() : '',
  }
  page.value = 1
  void reload()
}
function turn(value: number) {
  page.value = value
  void reload()
}
function exportData() {
  void action.run(() => download('battles', applied))
}
</script>
<template>
  <section>
    <div class="actions">
      <h2>队伍组成</h2>
      <button :disabled="loading" @click="reload">刷新</button>
      <button :disabled="action.busy.value" @click="exportData">导出当前查询 Excel</button>
    </div>
    <p class="muted">
      展示已采集战报中的队伍快照，包含用户、武将、战法、宝物与兵种。未采集的信息保留未知。
    </p>
    <details class="filter-panel">
      <summary>筛选队伍记录</summary>
      <form class="filters" @submit.prevent="search">
        <label>游戏战报编号<input v-model="filters.battle_key" /></label
        ><label>武将 ID<input v-model="filters.hero_ref" /></label
        ><label>战法 ID<input v-model="filters.skill_ref" /></label
        ><label
          >完整性<select v-model="filters.configuration_status">
            <option value="">全部</option>
            <option
              v-for="item in ['configuration_only', 'detail_only', 'complete', 'conflict']"
              :key="item"
              :value="item"
            >
              {{ label(item) }}
            </option>
          </select></label
        ><label
          >身份状态<select v-model="filters.identity_status">
            <option value="">全部</option>
            <option v-for="item in ['verified', 'unknown', 'conflict']" :key="item" :value="item">
              {{ label(item) }}
            </option>
          </select></label
        ><label
          >参与方<select v-model="filters.has_npc">
            <option value="">全部</option>
            <option value="false">仅玩家对战</option>
            <option value="true">仅含 NPC 守军</option>
          </select></label
        ><label>采集开始<input v-model="filters.captured_from" type="datetime-local" /></label
        ><label>采集结束<input v-model="filters.captured_to" type="datetime-local" /></label
        ><label
          >排序<select v-model="filters.sort_by">
            <option value="last_seen_at">最近采集</option>
            <option value="first_seen_at">首次采集</option>
            <option value="event_time_utc">事件时间（须核实）</option>
          </select></label
        ><label
          >顺序<select v-model="filters.sort_order">
            <option value="desc">降序</option>
            <option value="asc">升序</option>
          </select></label
        ><label
          >每页<select v-model.number="filters.page_size">
            <option :value="20">20</option>
            <option :value="50">50</option>
            <option :value="100">100</option>
          </select></label
        ><button :disabled="loading">查询</button>
      </form>
    </details>
    <RequestState
      :loading="loading"
      :error="error || action.error.value"
      :empty="data?.items.length === 0"
    />
    <template v-if="data"
      ><p class="muted">
        赛季：{{ data.season ? `S${data.season.seq} ${data.season.display_name}` : '无当前赛季' }} ·
        查询时间：{{ time(data.updated_at) }} · 共 {{ data.total }} 条快照记录
      </p>
      <article v-for="item in data.items" :key="item.id" class="team-record">
        <div class="actions record-meta">
          <span
            ><span class="muted">S{{ item.season_seq }}</span> · 来源战报
            <RouterLink :to="`/battles/${item.id}`">{{ item.battle_key }}</RouterLink></span
          >
          <span class="muted">采集于 {{ time(item.last_seen_at) }}</span>
          <span v-if="item.configuration_status === 'conflict'" class="error"
            >配置存在冲突，请核对来源</span
          >
        </div>
        <div class="team-sides">
          <div
            v-for="(side, index) in [item.attack_summary, item.defend_summary]"
            :key="index"
            class="team-side"
          >
            <TeamConfiguration
              :player-name="side.player_name"
              :alliance-name="side.alliance_name"
              :is-npc="side.is_npc"
              :title="index === 0 ? '进攻方队伍' : '防守方队伍'"
              :heroes="side.heroes ?? []"
            />
            <RouterLink
              :to="{
                path: `/battles/${item.id}`,
                query: { side: index === 0 ? 'attack' : 'defend' },
              }"
              :aria-label="`查看战报 ${item.battle_key} 的${index === 0 ? '进攻方' : '防守方'}配置`"
              >查看 / 补全配置</RouterLink
            >
          </div>
        </div>
      </article>
      <Pager
        :page="data.page"
        :page-size="data.page_size"
        :total="data.total"
        :loading="loading"
        @change="turn"
    /></template>
  </section>
</template>

<style scoped>
.actions h2 {
  margin: 0 auto 0 0;
}
.filter-panel {
  margin: 16px 0;
}
.filter-panel .filters {
  margin-top: 12px;
}
summary {
  cursor: pointer;
}
.team-record {
  padding: 14px;
}
.record-meta {
  margin-bottom: 12px;
  font-size: 12px;
}
.team-sides {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}
.team-side {
  min-width: 0;
}
.team-side > a {
  display: inline-block;
  margin-top: 6px;
  font-size: 12px;
}
@media (max-width: 760px) {
  .team-sides {
    grid-template-columns: 1fr;
  }
}
</style>
