<script setup lang="ts">
import { computed } from 'vue'
import { show, type Schema } from '../api'

const props = defineProps<{
  playerName?: string | null
  allianceName?: string | null
  isNpc?: boolean | null
  title: string
  heroes: Schema['BattleHeroSummary'][]
}>()
const positions = { camp: '大营', center: '中军', vanguard: '前锋' }
const positionNames = ['大营', '中军', '前锋']
function positionLabel(positionNo: number) {
  return positionNames[positionNo - 1] ?? `序号 ${positionNo}`
}
const lineup = computed(() => {
  const order = ['camp', 'center', 'vanguard']
  const rank = (hero: Schema['BattleHeroSummary']) => {
    const position = hero.screenshot_configuration?.position
    return position ? order.indexOf(position) : order.length + hero.position_no
  }
  return [...props.heroes].sort((a, b) => rank(a) - rank(b))
})
function skills(hero: Schema['BattleHeroSummary']) {
  return ([1, 2, 3] as const).map((slot) => {
    const skill = hero.skills.find((item) => item.slot_no === slot)
    return {
      slot,
      name:
        skill?.slot_status === 'confirmed_empty'
          ? '已确认空槽'
          : (skill?.skill_name ??
            hero.screenshot_configuration?.[`skill_${slot}`] ??
            (skill?.skill_ref
              ? `ID ${skill.skill_ref}`
              : skill?.slot_status === 'unknown'
                ? '无'
                : '未采集')),
      level: skill?.skill_level,
      unverified:
        skill?.slot_status === 'unknown' &&
        !!skill?.skill_ref &&
        !hero.screenshot_configuration?.[`skill_${slot}`],
    }
  })
}
</script>

<template>
  <div class="team-configuration">
    <div class="team-title">
      <h3>{{ isNpc ? 'NPC 守军' : (playerName ?? '用户名称未采集') }}</h3>
      <span v-if="isNpc" class="npc-badge">守军</span>
      <span v-if="allianceName" class="muted">联盟 {{ allianceName }}</span>
      <span class="muted">{{ title }}</span>
    </div>
    <p v-if="!heroes.length" class="muted">未采集到队伍配置</p>
    <div v-for="hero in lineup" :key="hero.id" class="hero-configuration">
      <div class="hero-title">
        <strong>{{ hero.hero_name ?? `ID ${hero.hero_ref}` }}</strong>
        <span v-if="hero.redness != null" class="redness">{{ hero.redness }}红</span>
        <span class="muted">等级 {{ show(hero.hero_level) }}</span>
        <span class="position muted">{{
          hero.screenshot_configuration?.position
            ? positions[hero.screenshot_configuration.position]
            : hero.position_status === 'confirmed'
              ? `展示位置 ${positionLabel(hero.position_no)}`
              : '展示位置未知'
        }}</span>
      </div>
      <ul class="skills" aria-label="战法配置">
        <li v-for="skill in skills(hero)" :key="skill.slot">
          <span class="slot">{{ skill.slot }}</span> {{ skill.name }}
          <small v-if="skill.level != null"> · {{ skill.level }}级</small>
          <small v-if="skill.unverified"> · 槽位未核实</small>
        </li>
      </ul>
      <dl>
        <dt>宝物</dt>
        <dd>
          {{ hero.treasure_name ?? (hero.treasure_ref ? `ID ${hero.treasure_ref}` : '未采集') }}
        </dd>
        <dt>兵种</dt>
        <dd>
          {{ hero.troop_type ?? '未采集'
          }}<small v-if="hero.troop_type_source === 'dictionary'"> （字典基础兵种）</small>
        </dd>
      </dl>
    </div>
  </div>
</template>

<style scoped>
.team-configuration {
  min-width: 0;
  padding: 14px;
  background: #f7f9f8;
  border-radius: 6px;
  overflow-wrap: anywhere;
}
.team-title,
.hero-title {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px 12px;
}
.redness {
  color: #b4232a;
  font-size: 12px;
  font-weight: 600;
}
.team-title {
  justify-content: space-between;
}
.team-title h3 {
  margin: 0;
}
.npc-badge {
  color: #8a5a00;
  background: #fdeccc;
  border: 1px solid #ecc98a;
  border-radius: 4px;
  padding: 1px 7px;
  font-size: 12px;
  font-weight: 600;
}
.hero-configuration {
  border-top: 1px solid #dce2df;
  margin-top: 12px;
  padding-top: 12px;
}
.position {
  margin-left: auto;
  font-size: 12px;
}
.skills {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 0;
  margin: 8px 0;
  list-style: none;
}
.skills li {
  background: white;
  border: 1px solid #e0e7e3;
  border-radius: 4px;
  padding: 3px 7px;
}
.slot {
  color: #657470;
  font-size: 11px;
}
dl {
  grid-template-columns: auto 1fr auto 1fr;
  gap: 4px 8px;
  margin: 0;
  font-size: 12px;
}
@media (max-width: 480px) {
  dl {
    grid-template-columns: auto 1fr;
  }
}
</style>
