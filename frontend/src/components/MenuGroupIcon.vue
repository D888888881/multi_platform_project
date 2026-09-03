<script setup lang="ts">
import type { MenuGroupIconName } from '../stores/platform'

defineProps<{
  name: MenuGroupIconName
}>()
</script>

<template>
  <svg
    v-if="name === 'overview'"
    class="icon-svg"
    viewBox="0 0 20 20"
    fill="none"
    aria-hidden="true"
  >
    <rect x="2.5" y="2.5" width="6.5" height="5.5" rx="1.5" stroke="currentColor" stroke-width="1.5" />
    <rect x="11" y="2.5" width="6.5" height="8.5" rx="1.5" stroke="currentColor" stroke-width="1.5" />
    <rect x="2.5" y="10.5" width="6.5" height="7" rx="1.5" stroke="currentColor" stroke-width="1.5" />
    <path
      d="M13.5 14.5h2M13.5 17h2"
      stroke="currentColor"
      stroke-width="1.5"
      stroke-linecap="round"
    />
  </svg>

  <svg
    v-else-if="name === 'inventory'"
    class="icon-svg"
    viewBox="0 0 20 20"
    fill="none"
    aria-hidden="true"
  >
    <path
      d="M10 3.5 4 6.75v6.5L10 16.5l6-3.25v-6.5L10 3.5Z"
      stroke="currentColor"
      stroke-width="1.5"
      stroke-linejoin="round"
    />
    <path
      d="M10 10.25 16 7M10 10.25v6.25M10 10.25 4 7"
      stroke="currentColor"
      stroke-width="1.5"
      stroke-linejoin="round"
    />
  </svg>

  <svg
    v-else-if="name === 'fulfillment'"
    class="icon-svg"
    viewBox="0 0 20 20"
    fill="none"
    aria-hidden="true"
  >
    <rect
      x="3"
      y="5.5"
      width="14"
      height="10"
      rx="1.5"
      stroke="currentColor"
      stroke-width="1.5"
    />
    <path
      d="M7 5.5V4.25a3 3 0 0 1 6 0V5.5"
      stroke="currentColor"
      stroke-width="1.5"
      stroke-linecap="round"
    />
    <path
      d="M7.5 10.5 9.25 12.25 12.75 8.75"
      stroke="currentColor"
      stroke-width="1.5"
      stroke-linecap="round"
      stroke-linejoin="round"
    />
  </svg>

  <svg
    v-else-if="name === 'config'"
    class="icon-svg"
    viewBox="0 0 20 20"
    fill="none"
    aria-hidden="true"
  >
    <circle cx="10" cy="10" r="2.25" stroke="currentColor" stroke-width="1.5" />
    <path
      d="M10 3.25v1.75M10 15v1.75M16.75 10h-1.75M5 10H3.25M14.6 5.4l-1.24 1.24M6.64 13.36l-1.24 1.24M14.6 14.6l-1.24-1.24M6.64 6.64 5.4 5.4"
      stroke="currentColor"
      stroke-width="1.5"
      stroke-linecap="round"
    />
  </svg>
</template>

<style scoped>
.icon-svg {
  width: 18px;
  height: 18px;
  display: block;
}
</style>
