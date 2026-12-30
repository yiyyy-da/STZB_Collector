<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue'
import { status, statusError, statusTime, streamState, startUpdates } from './state'
import { label, time } from './api'
let stop: (() => void) | undefined
onMounted(() => {
  stop = startUpdates()
})
onUnmounted(() => stop?.())
</script>
<template>
  <header>
    <h1>率土战情 <small>功能校验</small></h1>
    <a href="/docs" target="_blank" rel="noopener">API 文档 ↗</a>
  </header>
  <nav>
    <RouterLink to="/seasons">赛季管理</RouterLink><RouterLink to="/">概览与采集</RouterLink
    ><RouterLink to="/battles">队伍组成</RouterLink
    ><RouterLink to="/teams">队伍截图</RouterLink
    ><RouterLink to="/player-teams">玩家队伍</RouterLink
    ><RouterLink to="/lineup-stats">阵容胜率</RouterLink
    ><RouterLink to="/sieges">攻城与排行</RouterLink
    ><RouterLink to="/references">资料映射</RouterLink>
  </nav>
  <div class="summary">
    <span
      >当前赛季：{{
        status
          ? status.season
            ? `S${status.season.seq} ${status.season.display_name}`
            : status.season_status === 'available'
              ? '未创建'
              : '不可查询'
          : '加载中'
      }}</span
    ><span>采集：{{ status ? label(status.capture.status) : '加载中' }}</span
    ><span>SSE：{{ streamState }}</span
    ><span>状态查询：{{ time(statusTime) }}</span>
  </div>
  <p v-if="statusError" role="alert" class="error">{{ statusError }}；状态可能过期。</p>
  <p v-if="status && status.capture.status !== 'running'" class="notice">
    采集{{ label(status.capture.status) }}。最近成功消息：{{
      time(status.capture.last_message_at)
    }}；已有记录为历史数据。
  </p>
  <main><RouterView /></main>
  <footer>
    仅展示当前客户端可见的数据，覆盖范围未知。时间按浏览器本地时区显示，“未知”表示信息缺失。
  </footer>
</template>
