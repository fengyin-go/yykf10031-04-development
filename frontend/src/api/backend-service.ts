import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  remark?: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, remark: remark ?? null }),
  })
  return await response.json()
}

// ── 候补场地安置专用接口 ─────────────────────────────────────

export type RelocationBoardCourse = {
  活动id: number | null
  活动主题: string
  主讲传承人: string
  原上课地点: string
  安置单id: number | null
  安置状态: string
  候补场地: string
  使用时段: string
}

export type VenueSlot = {
  场地名称: string
  使用时段: string
  容量: string
  可用: boolean
  占用课程: string
}

export type RelocationBoard = {
  已撤销基地: string[]
  受影响课程: RelocationBoardCourse[]
  候补场地: VenueSlot[]
}

export async function loadRelocationBoard(): Promise<RelocationBoard> {
  const response = await request('/api/venue-relocation/board')
  if (!response.ok) throw new Error('换址看板读取失败')
  return await response.json()
}

export async function loadAvailableVenues(): Promise<VenueSlot[]> {
  const response = await request('/api/venue-relocation/available-venues')
  if (!response.ok) throw new Error('候补场地读取失败')
  const payload = await response.json()
  return payload.候补场地 as VenueSlot[]
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}
