<script setup lang="ts">
withDefaults(defineProps<{ name: string; size?: number; stroke?: number }>(), {
  size: 16,
  stroke: 1.6,
})
</script>

<template>
  <svg
    class="icon"
    :width="size"
    :height="size"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    :stroke-width="stroke"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"
  >
    <template v-if="name === 'board'">
      <rect x="4.5" y="4.5" width="15" height="15" rx="2" />
      <rect x="9" y="9" width="6" height="6" rx="1" />
      <path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M6.8 2.5v2M17.2 2.5v2M6.8 19.5v2M17.2 19.5v2M2.5 6.8h2M2.5 17.2h2M19.5 6.8h2M19.5 17.2h2" />
    </template>
    <template v-else-if="name === 'chip'">
      <rect x="6" y="6" width="12" height="12" rx="1.8" />
      <rect x="9.5" y="9.5" width="5" height="5" rx="0.8" />
      <path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3" />
    </template>
    <template v-else-if="name === 'memory'">
      <rect x="2.5" y="7.5" width="19" height="9" rx="1.5" />
      <path d="M6 7.5v9M18 7.5v9M8.8 11v2M11.6 11v2M14.4 11v2M17.2 11v2" />
      <path d="M5 16.5v3M9.5 16.5v3M14.5 16.5v3M19 16.5v3" />
    </template>
    <template v-else-if="name === 'network'">
      <path d="M4 7.5h13M14 4.5l3 3-3 3" />
      <path d="M20 16.5H7M10 13.5l-3 3 3 3" />
    </template>
    <template v-else-if="name === 'thermometer'">
      <path d="M10 4.6a2 2 0 0 1 4 0v8.2a4.2 4.2 0 1 1-4 0Z" />
      <path d="M12 9v7.6" />
      <circle cx="12" cy="17.4" r="1.3" />
    </template>
    <template v-else-if="name === 'gauge'">
      <path d="M4 17a8.5 8.5 0 1 1 16 0" />
      <path d="M12 15.5 16 10" />
      <circle cx="12" cy="17" r="1.4" />
    </template>
    <template v-else-if="name === 'layers'">
      <path d="M12 3 21 7.5 12 12 3 7.5 12 3Z" />
      <path d="m3 12 9 4.5 9-4.5M3 16.5 12 21l9-4.5" />
    </template>
    <template v-else-if="name === 'ssd'">
      <rect x="2.5" y="6.5" width="19" height="11" rx="1.8" />
      <path d="M6 10v4M8.8 10v4M11.6 10v4M14.4 10v4" />
      <circle cx="18.2" cy="10.2" r="0.7" />
      <path d="M17 12.6h2" />
    </template>
    <template v-else-if="name === 'sdcard'">
      <path d="M6 4a1.5 1.5 0 0 1 1.5-1.5h6L18 7v13a1.5 1.5 0 0 1-1.5 1.5h-9A1.5 1.5 0 0 1 6 20Z" />
      <path d="M9 7v4M11.2 7v4M13.4 7v4M13.5 2.5V7" />
    </template>
    <template v-else-if="name === 'hdd'">
      <rect x="2.5" y="6" width="19" height="12" rx="2" />
      <circle cx="17" cy="14.8" r="1.3" />
      <path d="M2.5 12h19M6 14.8h4" />
    </template>
    <template v-else-if="name === 'usb'">
      <rect x="8.5" y="2.5" width="7" height="5" rx="1" />
      <path d="M12 7.5v13M9 20.5h6M9 12h6" />
      <path d="M9 16h6" />
    </template>
    <template v-else-if="name === 'container'">
      <path d="m12 2.8 8 4.4v9.6l-8 4.4-8-4.4V7.2Z" />
      <path d="m4 7.2 8 4.4 8-4.4M12 11.6v9.6M8 5l8 4.5" />
    </template>
    <template v-else-if="name === 'fan'">
      <circle cx="12" cy="12" r="2.2" />
      <path d="M12 9.8c-.6-3.2.2-6.3 2.6-6.3 2.3 0 3.3 2.6 1.2 6.1M14.2 12c3.2-.6 6.3.2 6.3 2.6 0 2.3-2.6 3.3-6.1 1.2M12 14.2c.6 3.2-.2 6.3-2.6 6.3-2.3 0-3.3-2.6-1.2-6.1M9.8 12c-3.2.6-6.3-.2-6.3-2.6 0-2.3 2.6-3.3 6.1-1.2" />
    </template>
    <template v-else-if="name === 'shield'">
      <path d="M12 2.8 19 6v5.4c0 4.5-2.9 7.6-7 9.4-4.1-1.8-7-4.9-7-9.4V6Z" />
      <path d="m9 12 2.2 2.2L15.4 10" />
    </template>
    <template v-else-if="name === 'folder'">
      <path d="M3.5 7.5a2 2 0 0 1 2-2h4.2l2 2.2h6.8a2 2 0 0 1 2 2v7.8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2Z" />
    </template>
    <template v-else-if="name === 'file'">
      <path d="M6 3.5h7l5 5V20a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V4.5a1 1 0 0 1 1-1Z" />
      <path d="M13 3.5V9h5" />
    </template>
    <template v-else-if="name === 'link'">
      <path d="M10.2 13.8a3.8 3.8 0 0 0 5.4 0l2.8-2.8a3.8 3.8 0 1 0-5.4-5.4l-1.5 1.5" />
      <path d="M13.8 10.2a3.8 3.8 0 0 0-5.4 0l-2.8 2.8a3.8 3.8 0 1 0 5.4 5.4l1.5-1.5" />
    </template>
    <template v-else-if="name === 'server'">
      <rect x="3.5" y="3.5" width="17" height="7" rx="1.6" />
      <rect x="3.5" y="13.5" width="17" height="7" rx="1.6" />
      <path d="M7 7h.01M7 17h.01M10.5 7h5M10.5 17h5" />
    </template>
    <template v-else-if="name === 'terminal'">
      <rect x="2.8" y="4.5" width="18.4" height="15" rx="2" />
      <path d="m7 9.5 3 2.5-3 2.5M13 14.5h4" />
    </template>
    <template v-else-if="name === 'clock'">
      <circle cx="12" cy="12" r="8.6" />
      <path d="M12 7.2V12l3.2 2" />
    </template>
    <template v-else-if="name === 'sliders'">
      <path d="M4 7.5h9M17 7.5h3M4 16.5h3M11 16.5h9" />
      <circle cx="15" cy="7.5" r="2" />
      <circle cx="9" cy="16.5" r="2" />
    </template>
    <template v-else-if="name === 'power'">
      <path d="M12 3v8" />
      <path d="M7.2 6.2a7.4 7.4 0 1 0 9.6 0" />
    </template>
    <template v-else-if="name === 'refresh'">
      <path d="M20 12a8 8 0 1 1-2.4-5.7" />
      <path d="M20 3.5V8h-4.5" />
    </template>
    <template v-else-if="name === 'upload'">
      <path d="M12 20V4.5" />
      <path d="m6 10.5 6-6 6 6" />
    </template>
    <template v-else-if="name === 'download'">
      <path d="M12 4v15.5" />
      <path d="m6 13.5 6 6 6-6" />
    </template>
    <template v-else-if="name === 'trash'">
      <path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5" />
    </template>
    <template v-else-if="name === 'up'">
      <path d="M12 19V5M6 11l6-6 6 6" />
    </template>
    <template v-else-if="name === 'home'">
      <path d="m3.5 10.5 8.5-7 8.5 7" />
      <path d="M5.5 9.5v10h13v-10M10 19.5v-5h4v5" />
    </template>
    <template v-else-if="name === 'arrow-right'">
      <path d="M4.5 12h15M13.5 5.5 20 12l-6.5 6.5" />
    </template>
    <template v-else-if="name === 'copy'">
      <rect x="8.5" y="8.5" width="12" height="12" rx="1.6" />
      <path d="M15.5 5.5v-1a1 1 0 0 0-1-1h-10a1 1 0 0 0-1 1v10a1 1 0 0 0 1 1h1" />
    </template>
    <template v-else-if="name === 'logout'">
      <path d="M14.5 4H18a1.5 1.5 0 0 1 1.5 1.5v13A1.5 1.5 0 0 1 18 20h-3.5" />
      <path d="M9.5 8 5.5 12l4 4M5.5 12h10" />
    </template>
    <template v-else-if="name === 'list'">
      <path d="M9 6h11M9 12h11M9 18h11" />
      <path d="M4.2 6h.01M4.2 12h.01M4.2 18h.01" stroke-width="2.2" />
    </template>
    <template v-else-if="name === 'play'">
      <path d="M7 4.8v14.4L19 12Z" />
    </template>
    <template v-else-if="name === 'pause'">
      <path d="M8.5 5v14M15.5 5v14" stroke-width="2.4" />
    </template>
    <template v-else-if="name === 'menu'">
      <path d="M4 7h16M4 12h16M4 17h16" />
    </template>
    <template v-else-if="name === 'plus'">
      <path d="M12 5v14M5 12h14" />
    </template>
    <template v-else-if="name === 'chevron'">
      <path d="m9 5 7 7-7 7" />
    </template>
    <template v-else-if="name === 'check'">
      <path d="m5 12.5 4.5 4.5L19 7" />
    </template>
    <template v-else-if="name === 'dot'">
      <circle cx="12" cy="12" r="4" fill="currentColor" stroke="none" />
    </template>
  </svg>
</template>
