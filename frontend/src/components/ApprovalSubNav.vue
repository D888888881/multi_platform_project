<script setup lang="ts">
import { RouterLink } from 'vue-router'
</script>

<template>
  <nav class="sub-nav" aria-label="注册审批">
    <RouterLink to="/app/approvals" class="tab" active-class="active" exact-active-class="active">
      待审批
    </RouterLink>
    <RouterLink
      to="/app/approvals/history"
      class="tab"
      active-class="active"
    >
      审批记录
    </RouterLink>
    <RouterLink to="/app/users" class="tab" active-class="active">
      用户管理
    </RouterLink>
  </nav>
</template>

<style scoped>
.sub-nav {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 12px 0 4px;
}
.tab {
  padding: 6px 14px;
  border-radius: 980px;
  font-size: 13px;
  text-decoration: none;
  color: var(--text-muted, #666);
  border: 1px solid var(--border);
  background: var(--bg);
}
.tab:hover {
  color: var(--text);
  border-color: rgba(0, 122, 255, 0.35);
}
.tab.active {
  color: #005ecb;
  border-color: rgba(0, 122, 255, 0.45);
  background: rgba(0, 122, 255, 0.08);
  font-weight: 600;
}
</style>
