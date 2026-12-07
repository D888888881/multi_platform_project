/** 店铺团队筛选/展示（value 与后端 Shop.team 一致） */
export const TEAM_OPTIONS = [
  { value: 'hongge', label: 'TikTok团队' },
  { value: 'liping', label: '多平台团队' },
] as const

export const TEAM_FILTER_OPTIONS = [
  { value: '', label: '全部团队' },
  ...TEAM_OPTIONS,
] as const

export const SKU_LINKS_TEAM_OPTIONS = [
  { value: '', label: '全部店铺' },
  ...TEAM_OPTIONS,
] as const
