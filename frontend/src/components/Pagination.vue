<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = withDefaults(
  defineProps<{
    page: number
    pageSize: number
    total: number
    pageSizeOptions?: number[]
  }>(),
  {
    pageSizeOptions: () => [10, 20, 50, 100],
  },
)

const emit = defineEmits<{
  'update:page': [number]
  'update:pageSize': [number]
}>()

const jumpDraft = ref(String(props.page))

const totalPages = computed(() =>
  props.total > 0 ? Math.max(1, Math.ceil(props.total / props.pageSize)) : 1,
)

const rangeText = computed(() => {
  if (props.total <= 0) return '共 0 条'
  const start = (props.page - 1) * props.pageSize + 1
  const end = Math.min(props.page * props.pageSize, props.total)
  return `第 ${start}-${end} 条，共 ${props.total} 条`
})

watch(
  () => props.page,
  (p) => {
    jumpDraft.value = String(p)
  },
)

function go(p: number) {
  const next = Math.min(Math.max(1, p), totalPages.value)
  if (next !== props.page) emit('update:page', next)
}

function onPageSizeChange(e: Event) {
  const v = Number((e.target as HTMLSelectElement).value)
  emit('update:pageSize', v)
  emit('update:page', 1)
}

function onJump() {
  const n = parseInt(jumpDraft.value, 10)
  if (Number.isNaN(n)) {
    jumpDraft.value = String(props.page)
    return
  }
  go(n)
}
</script>

<template>
  <div class="pager">
    <span class="pager-info muted">{{ rangeText }}</span>

    <div class="pager-controls">
      <label class="size">
        每页
        <select :value="pageSize" aria-label="每页条数" @change="onPageSizeChange">
          <option v-for="n in pageSizeOptions" :key="n" :value="n">{{ n }}</option>
        </select>
        条
      </label>

      <button type="button" class="nav" :disabled="page <= 1" @click="go(page - 1)">
        上一页
      </button>
      <span class="page-num">{{ page }} / {{ totalPages }}</span>
      <button
        type="button"
        class="nav"
        :disabled="page >= totalPages"
        @click="go(page + 1)"
      >
        下一页
      </button>

      <form class="jump" @submit.prevent="onJump">
        <span>跳至</span>
        <input
          v-model="jumpDraft"
          type="number"
          min="1"
          :max="totalPages"
          aria-label="跳转页码"
        />
        <span>页</span>
        <button type="submit" class="go">确定</button>
      </form>
    </div>
  </div>
</template>

<style scoped>
.pager {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 14px 4px 18px;
  border-top: 1px solid var(--border);
  margin-top: 4px;
}

.pager-info {
  font-size: 13px;
}

.pager-controls {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  font-size: 13px;
}

.size {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-secondary);
}

.size select {
  border: 1px solid var(--border);
  background: var(--bg);
  border-radius: 8px;
  padding: 6px 8px;
  color: var(--text);
}

.nav,
.go {
  border: 1px solid var(--border);
  background: var(--bg-elevated);
  border-radius: 8px;
  padding: 6px 12px;
  cursor: pointer;
  color: var(--text);
  font-size: 13px;
}

.nav:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.nav:not(:disabled):hover,
.go:hover {
  border-color: rgba(0, 113, 227, 0.35);
  color: var(--accent);
}

.page-num {
  font-variant-numeric: tabular-nums;
  color: var(--text-secondary);
  min-width: 4.5em;
  text-align: center;
}

.jump {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--text-secondary);
}

.jump input {
  width: 56px;
  border: 1px solid var(--border);
  background: var(--bg);
  border-radius: 8px;
  padding: 6px 8px;
  color: var(--text);
  text-align: center;
}

@media (max-width: 720px) {
  .pager {
    flex-direction: column;
    align-items: stretch;
  }

  .pager-controls {
    justify-content: flex-start;
  }
}
</style>
