<script setup lang="ts">
defineProps<{ page: number; pageSize: number; total: number; loading: boolean }>()
const emit = defineEmits<{ change: [page: number] }>()
</script>
<template>
  <div class="actions">
    <button :disabled="loading || page <= 1" @click="emit('change', page - 1)">上一页</button
    ><span>第 {{ page }} 页 · 共 {{ total }} 条</span
    ><button :disabled="loading || page * pageSize >= total" @click="emit('change', page + 1)">
      下一页
    </button>
  </div>
</template>
