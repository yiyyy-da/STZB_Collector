<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import { get, time, type Schema } from '../api'
import Pager from '../components/Pager.vue'
import RequestState from '../components/RequestState.vue'
import { useRequest } from '../useRequest'

type Page = Schema['LineupStatsPage']
type Item = Schema['LineupTeamItem']
type SortKey = 'battles' | 'win_rate' | 'draw_rate'
const heroName = ref('')
const min = ref('1')
const sort = ref<SortKey>('battles')
const applied = shallowRef<{ hero: string; min: string; sort: SortKey; page: number }>({
  hero: '',
  min: '1',
  sort: 'battles',
  page: 1,
})
const { data, loading, error, reload } = useRequest(async () => {
  const current = applied.value
  return await get<Page>('/lineup-stats', {
    hero_name: current.hero || undefined,
    min_battles: Math.max(1, Number(current.min) || 1),
    sort_by: current.sort,
    page: current.page,
  })
})
function search() {
  applied.value = {
    hero: heroName.value.trim(),
    min: min.value.trim() || '1',
    sort: sort.value,
    page: 1,
  }
  void reload()
}
function changePage(next: number) {
  applied.value = { ...applied.value, page: next }
  void reload()
}
const expanded = ref<Set<string>>(new Set())
function toggle(signature: string) {
  const next = new Set(expanded.value)
  if (next.has(signature)) next.delete(signature)
  else next.add(signature)
  expanded.value = next
}
function winRateText(stats: Item['battle_stats']) {
  if (stats.win_rate == null) return '—'
  return `${(stats.win_rate * 100).toFixed(1)}%`
}
function drawRateText(stats: Item['battle_stats']) {
  if (stats.draw_rate == null) return '—'
  return `${(stats.draw_rate * 100).toFixed(1)}%`
}
function heroTitle(hero: Item['heroes'][number]) {
  return hero.hero_name ?? (hero.hero_ref ? `ID ${hero.hero_ref}` : '未知')
}
const positionLabels = ['大营', '中军', '前锋']
function positionLabel(positionNo: number) {
  return positionLabels[positionNo - 1] ?? `位置${positionNo}`
}
function skillTitle(skill: Item['heroes'][number]['skills'][number]) {
  return skill.skill_name ?? (skill.skill_ref ? `ID ${skill.skill_ref}` : '未知')
}
</script>

<template>
  <section>
    <h2>阵容胜率统计</h2>
    <p class="muted">
      按武将组合（三武将 +
      站位）跨玩家聚合统计全部队伍的胜率，组内再按战法组合拆分版本分别统计。口径：取战斗时刻的阵容快照；不看等级、红度、宝物、兵种；只统计主力对主力的可判定战局（无
      NPC、双方均有完整配置）；跨赛季累计，清除赛季数据不影响本页统计；胜负以首个核对结果为准。武将名称为模糊包含匹配。
    </p>
    <form class="filters" @submit.prevent="search">
      <label>武将名称<input v-model="heroName" maxlength="128" /></label>
      <label>最少场次<input v-model="min" type="number" min="1" step="1" /></label>
      <label
        >排序<select v-model="sort">
          <option value="battles">按场次</option>
          <option value="win_rate">按胜率</option>
          <option value="draw_rate">按平局率</option>
        </select></label
      >
      <button :disabled="loading">查询</button>
    </form>
    <div class="actions">
      <h2>统计结果</h2>
      <button :disabled="loading" @click="reload">刷新</button>
    </div>
    <RequestState :loading="loading" :error="error" :empty="!!data && !data.total" />
    <template v-if="data?.items.length">
      <p class="muted">
        查询时间：{{ time(data.updated_at) }} · 共 {{ data.total }} 支队伍组合（跨赛季累计）
      </p>
      <article v-for="item in data.items" :key="item.signature" class="lineup-record">
        <div class="record-meta">
          <span>{{ item.player_count }} 名玩家使用过</span>
          <span>跨 {{ item.season_count }} 个赛季</span>
          <span class="muted">最近出现 {{ time(item.last_seen_at) }}</span>
          <button class="link" @click="toggle(item.signature)">
            {{
              expanded.has(item.signature)
                ? '收起版本明细'
                : `版本明细（${item.versions.length} 个战法版本）`
            }}
          </button>
        </div>
        <p class="battle-stats">
          参战 {{ item.battle_stats.battles }} 场 ·
          <span class="win">{{ item.battle_stats.wins }} 胜</span> ·
          <span class="loss">{{ item.battle_stats.losses }} 负</span> ·
          {{ item.battle_stats.draws }} 平 · 胜率
          <strong>{{ winRateText(item.battle_stats) }}</strong> · 平局率
          <strong>{{ drawRateText(item.battle_stats) }}</strong>
          <small
            v-if="
              item.battle_stats.battles >
              item.battle_stats.wins + item.battle_stats.losses + item.battle_stats.draws
            "
            class="muted"
          >
            （含
            {{
              item.battle_stats.battles -
              item.battle_stats.wins -
              item.battle_stats.losses -
              item.battle_stats.draws
            }}
            场未核对）
          </small>
        </p>
        <ul class="heroes">
          <li v-for="(hero, heroIndex) in item.heroes" :key="heroIndex">
            <small class="slot">{{ positionLabel(hero.position_no) }}</small>
            <strong>{{ heroTitle(hero) }}</strong>
          </li>
        </ul>
        <div v-if="expanded.has(item.signature)" class="versions">
          <p v-if="!item.versions.length" class="muted">暂无战法版本明细</p>
          <div v-for="version in item.versions" :key="version.signature" class="version">
            <p class="battle-stats">
              参战 {{ version.battle_stats.battles }} 场 ·
              <span class="win">{{ version.battle_stats.wins }} 胜</span> ·
              <span class="loss">{{ version.battle_stats.losses }} 负</span> ·
              {{ version.battle_stats.draws }} 平 · 胜率
              <strong>{{ winRateText(version.battle_stats) }}</strong> · 平局率
              <strong>{{ drawRateText(version.battle_stats) }}</strong>
              <small class="muted">
                （{{ version.player_count }} 名玩家 / 跨 {{ version.season_count }} 个赛季）
              </small>
            </p>
            <ul class="skills">
              <li v-for="(hero, heroIndex) in version.heroes" :key="heroIndex">
                <small class="slot">{{ positionLabel(hero.position_no) }}</small>
                {{ heroTitle(hero) }}
                <ul v-if="hero.skills.length" class="skills">
                  <li v-for="(skill, skillIndex) in hero.skills" :key="skillIndex">
                    <span class="slot">{{ skill.slot_no }}</span> {{ skillTitle(skill) }}
                  </li>
                </ul>
              </li>
            </ul>
          </div>
        </div>
      </article>
      <Pager
        :page="data.page"
        :page-size="data.page_size"
        :total="data.total"
        :loading="loading"
        @change="changePage"
      />
    </template>
  </section>
</template>

<style scoped>
section > h2 {
  margin-top: 0;
}
.lineup-record {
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
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 0;
  margin: 0;
  list-style: none;
}
.heroes > li {
  background: #f7f9f8;
  border: 1px solid #e0e7e3;
  border-radius: 4px;
  padding: 4px 8px;
}
.skills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0;
  margin: 6px 0 0;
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
.battle-stats {
  margin: 0 0 10px;
  font-size: 13px;
}
.battle-stats .win {
  color: #1c7a35;
  font-weight: 600;
}
.battle-stats .loss {
  color: #b4232a;
  font-weight: 600;
}
.link {
  background: none;
  border: none;
  color: #2f6f4f;
  cursor: pointer;
  padding: 0;
  font: inherit;
  text-decoration: underline;
}
.versions {
  border-top: 1px solid #e8ece9;
  margin-top: 10px;
  padding-top: 10px;
}
.version {
  border-top: 1px solid #e8ece9;
  padding-top: 8px;
}
.version:first-of-type {
  border-top: none;
  padding-top: 0;
}
.version > .skills {
  flex-direction: column;
  align-items: flex-start;
}
</style>
