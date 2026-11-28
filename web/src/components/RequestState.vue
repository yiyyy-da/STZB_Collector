<script setup lang="ts">
defineProps<{ loading?: boolean; error?: string; empty?: boolean }>()
</script>
<template>
  <p v-if="loading" role="status">正在加载…</p>
  <p v-if="error" role="alert" class="error">{{ error }}。已有数据显示可能过期。</p>
  <p v-if="!loading && !error && empty" class="muted">暂无记录；仅代表当前筛选下未采集到数据。</p>
</template>
