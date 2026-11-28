<script setup lang="ts">
import { ref, shallowRef } from 'vue'
import { get, time, type Schema } from '../api'
import Pager from '../components/Pager.vue'
import RequestState from '../components/RequestState.vue'
import { useRequest } from '../useRequest'

type Page = Schema['Page_PlayerTeamItem_']
type Item = Schema['PlayerTeamItem']
const positions = ['大营', '中军', '前锋']
const name = ref('')
const applied = shallowRef<{ name: string; page: number } | null>(null)
const { data, loading, error, reload } = useRequest(async () => {
  const current = applied.value
  if (!current) return null
  return await get<Page>('/player-teams', { player_name: current.name, page: current.page })
})
function search() {
  const value = name.value.trim()
  if (!value) return
  applied.value = { name: value, page: 1 }
  void reload()
}
function changePage(next: number) {
  if (!applied.value) return
  applied.value = { ...applied.value, page: next }
  void reload()
}
const sourceLabels: Record<Item['source'], string> = {
  battle: '战报快照',
  team_observation: '截图录入',
}
const sideLabels = { attack: '攻方', defend: '守方' }
function heroTitle(item: Item, hero: Item['heroes'][number]) {
  const name = hero.hero_name ?? (hero.hero_ref ? `ID ${hero.hero_ref}` : '未知')
  if (item.source === 'team_observation') return `${positions[hero.position_no - 1]} · ${name}`
  return hero.position_status === 'confirmed'
    ? `展示位置 ${hero.position_no} · ${name}`
    : `展示位置未知 · ${name}`
}
function skillTitle(skill: Item['heroes'][number]['skills'][number]) {
  if (skill.slot_status === 'confirmed_empty') return '已确认空槽'
  return skill.skill_name ?? (skill.skill_ref ? `ID ${skill.skill_ref}` : '未知')
}
</script>

<template>
  <section>
    <h2>按玩家查询队伍</h2>
    <p class="muted">
      合并展示已采集战报中的队伍快照与截图录入的队伍记录（仅当前赛季），玩家名称模糊包含匹配，只显示武将名称与战法配置。同一玩家的相同队伍配置只展示最近一次采集，等级变化不算新队伍。
    </p>
    <form class="filters" @submit.prevent="search">
      <label>玩家名称<input v-model="name" maxlength="128" /></label>
      <button :disabled="!name.trim() || loading">查询</button>
    </form>
    <template v-if="applied">
      <div class="actions">
        <h2>查询结果</h2>
        <button :disabled="loading" @click="reload">刷新</button>
      </div>
      <RequestState :loading="loading" :error="error" :empty="!!data && !data.total" />
      <template v-if="data?.items.length">
        <p class="muted">
          赛季：{{ data.season?.display_name ?? '无当前赛季' }} · 查询时间：{{
            time(data.updated_at)
          }}
          · 共 {{ data.total }} 支队伍
        </p>
        <article v-for="(item, index) in data.items" :key="index" class="team-record">
          <div class="record-meta">
            <span>{{ sourceLabels[item.source] }}</span>
            <span v-if="item.side_code">{{ sideLabels[item.side_code] }}</span>
            <span>{{ item.player_name ?? '玩家未知' }}</span>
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
              <strong>{{ heroTitle(item, hero) }}</strong>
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
