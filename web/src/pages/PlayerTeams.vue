<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import { get, download, time, type Schema, type Query } from '../api'
import Pager from '../components/Pager.vue'
import RequestState from '../components/RequestState.vue'
import { useRequest, useAction } from '../useRequest'

type Page = Schema['Page_PlayerTeamItem_']
type Item = Schema['PlayerTeamItem']
const name = ref('')
const alliance = ref('')
const applied = shallowRef<{ name: string; alliance: string; page: number } | null>(null)
const appliedFilters = shallowRef<Query>({})
const { data, loading, error, reload } = useRequest(async () => {
  const current = applied.value
  if (!current) return null
  return await get<Page>('/player-teams', {
    player_name: current.name || undefined,
    alliance_name: current.alliance || undefined,
    page: current.page,
  })
})
const alliances = useRequest(() => get<Schema['PlayerTeamAlliances']>('/player-teams/alliances'))
function filters(): Query {
  const query: Query = {}
  if (alliance.value) query.alliance_name = alliance.value
  const playerName = name.value.trim()
  if (playerName) query.player_name = playerName
  return query
}
function search() {
  const query = filters()
  if (!Object.keys(query).length) return
  appliedFilters.value = query
  applied.value = {
    name: String(query.player_name ?? ''),
    alliance: String(query.alliance_name ?? ''),
    page: 1,
  }
  void reload()
}
function refreshAll() {
  void alliances.reload()
  void reload()
}
function changePage(next: number) {
  if (!applied.value) return
  applied.value = { ...applied.value, page: next }
  void reload()
}
const action = useAction()
function exportData() {
  void action.run(() => download('player_teams', appliedFilters.value))
}
const sourceLabels: Record<Item['source'], string> = {
  battle: '战报采集',
  team_observation: '截图录入',
}
const sideLabels = { attack: '攻方', defend: '守方' }
function heroTitle(hero: Item['heroes'][number]) {
  return hero.hero_name ?? (hero.hero_ref ? `ID ${hero.hero_ref}` : '未知')
}
function skillTitle(skill: Item['heroes'][number]['skills'][number]) {
  if (skill.slot_status === 'confirmed_empty') return '已确认空槽'
  return skill.skill_name ?? (skill.skill_ref ? `ID ${skill.skill_ref}` : '未知')
}
</script>

<template>
  <section>
    <h2>按玩家或同盟查询队伍</h2>
    <p class="muted">
      合并展示队伍库（采集战报时按玩家与阵容去重入库的主力队伍，战法变化会保留为新版本）与截图录入的队伍记录（仅当前赛季），玩家名称模糊包含匹配，只显示武将名称与战法配置。相同队伍配置只展示最近一次采集，等级变化不算新队伍。选择同盟可查看该同盟全部已录入玩家的队伍；截图录入的队伍没有同盟字段，不参与同盟筛选。
    </p>
    <form class="filters" @submit.prevent="search">
      <label
        >同盟<select v-model="alliance">
          <option value="">全部（未选择）</option>
          <option
            v-for="item in alliances.data.value?.items"
            :key="item.alliance_name"
            :value="item.alliance_name"
          >
            {{ item.alliance_name }}（{{ item.player_count }} 名玩家 / {{ item.team_count }}
            支队伍）
          </option>
        </select></label
      >
      <label>玩家名称<input v-model="name" maxlength="128" /></label>
      <button :disabled="loading || (!name.trim() && !alliance)">查询</button>
      <button
        v-if="alliances.data.value?.items.length"
        :disabled="loading"
        @click.prevent="refreshAll"
      >
        刷新同盟
      </button>
    </form>
    <template v-if="applied">
      <div class="actions">
        <h2>查询结果</h2>
        <button :disabled="loading" @click="refreshAll">刷新</button>
        <button :disabled="action.busy.value || !data?.total" @click="exportData">
          导出当前结果 Excel
        </button>
      </div>
      <RequestState
        :loading="loading"
        :error="error || action.error.value"
        :empty="!!data && !data.total"
      />
      <template v-if="data?.items.length">
        <p class="muted">
          赛季：{{
            data.season ? `S${data.season.seq} ${data.season.display_name}` : '无当前赛季'
          }}
          · 查询时间：{{ time(data.updated_at) }} · 共 {{ data.total }} 支队伍
        </p>
        <article v-for="(item, index) in data.items" :key="index" class="team-record">
          <div class="record-meta">
            <span>{{ sourceLabels[item.source] }}</span>
            <span v-if="item.side_code">{{ sideLabels[item.side_code] }}</span>
            <span>{{ item.player_name ?? '玩家未知' }}</span>
            <span v-if="item.alliance_name">{{ item.alliance_name }}</span>
            <span v-if="item.team_name">{{ item.team_name }}</span>
            <span class="muted"
              >{{ item.source === 'battle' ? '采集于' : '录入于' }}
              {{ time(item.observed_at) }}</span
            >
            <RouterLink v-if="item.battle_id" :to="`/battles/${item.battle_id}`"
              >来源战报 {{ item.battle_key }}</RouterLink
            >
          </div>
          <p v-if="!item.heroes.length" class="muted">未采集到队伍配置</p>
          <ul class="heroes">
            <li v-for="(hero, heroIndex) in item.heroes" :key="heroIndex">
              <strong>{{ heroTitle(hero) }}</strong>
              <small v-if="hero.redness != null" class="redness">{{ hero.redness }}红</small>
              <small v-if="hero.troop_type" class="muted">〔{{ hero.troop_type }}〕</small>
              <ul v-if="hero.skills.length" class="skills">
                <li v-for="(skill, skillIndex) in hero.skills" :key="skillIndex">
                  <span class="slot">{{ skill.slot_no }}</span> {{ skillTitle(skill) }}
                  <small v-if="skill.skill_level != null"> · {{ skill.skill_level }}级</small>
                </li>
              </ul>
              <span v-else class="muted"> · 战法未记录</span>
            </li>
          </ul>
        </article>
        <Pager
          :page="data.page"
          :page-size="data.page_size"
          :total="data.total"
          :loading="loading"
          @change="changePage"
        />
      </template>
    </template>
  </section>
</template>

<style scoped>
section > h2 {
  margin-top: 0;
}
.team-record {
  padding: 14px;
}
.record-meta {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin-bottom: 10px;
  font-size: 12px;
}
.heroes {
  padding: 0;
  margin: 0;
  list-style: none;
}
.heroes > li {
  border-top: 1px solid #dce2df;
  padding: 10px 0 0;
  margin-top: 10px;
}
.redness {
  color: #b4232a;
  font-weight: 600;
}
.skills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0;
  margin: 8px 0 0;
  list-style: none;
}
.skills li {
  background: #f7f9f8;
  border: 1px solid #e0e7e3;
  border-radius: 4px;
  padding: 3px 7px;
}
.slot {
  color: #657470;
  font-size: 11px;
}
</style>
