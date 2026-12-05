import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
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
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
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

export type ImportResult = {
  ok: boolean
  message: string
  entry?: {
    batch?: EntryRow | null
    summary?: Record<string, number>
    reused?: boolean
    items?: Record<string, unknown>[]
  } | null
}

function bytesToBase64(bytes: Uint8Array): string {
  let binary = ''
  const chunk = 0x8000
  for (let index = 0; index < bytes.length; index += chunk) {
    binary += String.fromCharCode(...bytes.subarray(index, index + chunk))
  }
  return btoa(binary)
}

export async function importOfflineLabels(
  file: File,
  sourceReview: string,
  operator: string,
): Promise<ImportResult> {
  const content_base64 = bytesToBase64(new Uint8Array(await file.arrayBuffer()))
  const response = await request('/api/train_data/import', {
    method: 'POST',
    body: JSON.stringify({ filename: file.name, content_base64, source_review: sourceReview, operator }),
  })
  return await response.json()
}

export async function acceptTrainData(
  batchNumber?: string,
): Promise<ImportResult> {
  const query = batchNumber ? `?batch_number=${encodeURIComponent(batchNumber)}` : ''
  const response = await request(`/api/train_data/accept${query}`, { method: 'POST' })
  return await response.json()
}

export async function loadSourceRows(
  params: Record<string, string>,
): Promise<{ items: Record<string, unknown>[]; total: number }> {
  const response = await request(`/api/train_data/source?${new URLSearchParams(params)}`)
  if (!response.ok) throw new Error('来源凭据读取失败')
  return await response.json()
}

export type EvidenceRow = {
  file_row: Record<string, unknown>
  online_confirmation: Record<string, unknown>
  consistent: boolean
  differences: string[]
  current_state: string
  can_adopt: boolean
}

export type EvidenceResult = {
  feedback: EntryRow
  file_rows: EvidenceRow[]
  summary: Record<string, number>
}

export async function loadFeedbackEvidence(id: number): Promise<EvidenceResult> {
  const response = await request(`/api/feedback/${id}/evidence`)
  if (!response.ok) throw new Error('纠错依据读取失败')
  return await response.json()
}
