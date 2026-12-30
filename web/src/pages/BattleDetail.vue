<script setup lang="ts">
import { computed, watch } from 'vue'
import { useRoute } from 'vue-router'
import { get, time, show, label, type Schema } from '../api'
import { useRequest } from '../useRequest'
import RequestState from '../components/RequestState.vue'
import BattleConfigurationForm from '../components/BattleConfigurationForm.vue'
import TeamConfiguration from '../components/TeamConfiguration.vue'
const route = useRoute()
const { data, loading, error, reload } = useRequest(() =>
  get<Schema['BattleDetail']>(`/battles/${encodeURIComponent(String(route.params.id))}`),
)
watch(() => route.params.id, reload)
const sides = computed(() =>
  (['attack', 'defend'] as const).map((code) => ({
    code,
    title: code === 'attack' ? '进攻方' : '防守方',
    snapshot: data.value?.sides.find((item) => item.side_code === code),
  })),
)
</script>
<template>
  <section>
    <div class="actions">
      <RouterLink to="/battles">← 队伍组成列表</RouterLink
      ><button :disabled="loading" @click="reload">刷新详情</button>
    </div>
    <RequestState :loading="loading" :error="error" />
    <template v-if="data && data.id === String(route.params.id)"
      ><h2>队伍配置</h2>
      <p class="muted">
        赛季：{{ data.season ? `S${data.season.seq} ${data.season.display_name}` : '未知' }} ·
        来源战报 {{ data.battle_key }} · 最近采集
        {{ time(data.last_seen_at) }}。配置为该场战斗的历史快照。
      </p>
      <p v-if="data.configuration_status === 'conflict'" class="notice">
        配置存在冲突，请核对来源后使用。
      </p>
      <p v-else-if="data.configuration_status === 'detail_only'" class="notice">
        该战报只采集到战斗详情，逐回合统计已暂存，但队伍配置还没采到：请在采集运行时于游戏里重新打开或切换战报列表（个人/同盟/收藏、翻页均可），让包含这封战报的列表重新加载。配置一到，统计会自动补全入库。
      </p>
      <BattleConfigurationForm
        v-if="data.season_id"
        :key="data.id"
        :battle="data"
        :preferred-side="
          route.query.side === 'attack' || route.query.side === 'defend'
            ? route.query.side
            : undefined
        "
        @saved="reload"
      />
      <div class="battle-sides">
        <div
          v-for="{ code, title, snapshot } in sides"
          :key="code"
          class="battle-side"
          :class="{ 'selected-side': route.query.side === code }"
        >
          <TeamConfiguration
            :player-name="snapshot?.player_name"
            :alliance-name="snapshot?.alliance_name"
            :is-npc="snapshot?.is_npc"
            :title="title + '队伍'"
            :heroes="snapshot?.heroes ?? []"
          />
          <details v-if="snapshot?.heroes.some((hero) => hero.stats.length)" class="stats-panel">
            <summary>查看已解析战斗统计</summary>
            <div v-for="hero in snapshot.heroes" :key="hero.id">
              <h3>{{ hero.hero_name ?? hero.hero_ref }} · 等级 {{ show(hero.hero_level) }}</h3>
              <p v-if="!hero.stats.length" class="muted">统计未采集或未解析。</p>
              <div v-else class="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>统计 / 战法 ID</th>
                      <th>槽位</th>
                      <th>发动</th>
                      <th>杀伤</th>
                      <th>救援</th>
                      <th>状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="stat in hero.stats" :key="stat.id">
                      <td>{{ stat.stat_key }} / {{ show(stat.skill_ref) }}</td>
                      <td>{{ show(stat.skill_slot_no) }}</td>
                      <td>{{ show(stat.activation_count) }}</td>
                      <td>{{ show(stat.damage_amount) }}</td>
                      <td>{{ show(stat.rescue_amount) }}</td>
                      <td>{{ label(stat.stat_status) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </details>
        </div>
      </div>
      <details>
        <summary>采集状态与来源摘要</summary>
        <p>
          {{ label(data.configuration_status) }} · 身份{{ label(data.identity_status) }} · 内部 ID
          {{ data.id }}
        </p>
        <dl>
          <dt>事件时间</dt>
          <dd>{{ time(data.event_time_utc) }}</dd>
          <dt>首次 / 最近采集</dt>
          <dd>{{ time(data.first_seen_at) }} / {{ time(data.last_seen_at) }}</dd>
          <dt>来源隔离范围</dt>
          <dd>{{ data.identity_scope_key }}</dd>
        </dl>

        <p v-if="!data.sources.length">暂无来源摘要。</p>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th>消息 / 会话 ID</th>
                <th>采集时间</th>
                <th>解析状态 / 版本</th>
                <th>重复次数</th>
                <th>诊断</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="source in data.sources" :key="source.id">
                <td>
                  {{ source.source_message_id ?? source.id }} / {{ source.capture_session_id }}
                </td>
                <td>{{ time(source.captured_at) }}</td>
                <td>{{ label(source.parse_status) }} / {{ show(source.parser_version) }}</td>
                <td>{{ source.seen_count }}</td>
                <td>{{ source.error_code ?? '无' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </details>
    </template>
  </section>
</template>

<style scoped>
.battle-sides {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
  margin: 16px 0;
}
.battle-side {
  min-width: 0;
}
.selected-side > :first-child {
  outline: 2px solid #126b5b;
}
.stats-panel {
  margin-top: 12px;
}
summary {
  cursor: pointer;
}
@media (max-width: 760px) {
  .battle-sides {
    grid-template-columns: 1fr;
  }
}
</style>
