import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  AdoptionRow,
  EntryRow,
  ImportPreview,
  MethodVerificationOverview,
  OverviewResult,
  PageResult,
} from '@/data/types'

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

// ---- 方法验证核对单导入与采用 -------------------------------------------------

function encodeFile(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const dataUrl = String(reader.result ?? '')
      resolve(dataUrl.slice(dataUrl.indexOf(',') + 1))
    }
    reader.onerror = () => reject(new Error('核对单文件读取失败'))
    reader.readAsDataURL(file)
  })
}

function importBody(file: File, contentBase64: string, methodNumber: string) {
  return JSON.stringify({
    filename: file.name,
    content_base64: contentBase64,
    method_number: methodNumber || null,
  })
}

async function postImport(url: string, body: string): Promise<ImportPreview> {
  const response = await request(url, { method: 'POST', body })
  const result = (await response.json()) as ImportPreview & { detail?: string }
  if (!response.ok) throw new Error(result.detail ?? '核对单读取失败')
  return result
}

export async function previewImport(
  file: File,
  methodNumber = '',
): Promise<ImportPreview> {
  return postImport('/api/validation/imports/preview', importBody(file, await encodeFile(file), methodNumber))
}

export async function commitImport(
  file: File,
  methodNumber = '',
): Promise<ImportPreview> {
  return postImport('/api/validation/imports', importBody(file, await encodeFile(file), methodNumber))
}

export async function confirmImport(id: number, operator = ''): Promise<ActionResult> {
  const response = await request(`/api/validation/${id}/confirm`, {
    method: 'POST',
    body: JSON.stringify({ operator }),
  })
  return await response.json()
}

export async function reviseImport(
  id: number,
  values: { 回收率值?: string; line_number?: number; operator?: string },
): Promise<ActionResult> {
  const response = await request(`/api/validation/${id}/revise`, {
    method: 'POST',
    body: JSON.stringify(values),
  })
  return await response.json()
}

export async function validationSource(id: number): Promise<EntryRow & {
  原文件?: string
  原文件行号?: number
  数据行号?: number
  回收率原值?: string
  回收率数值?: number | null
  退件原因?: string
}> {
  const response = await request(`/api/validation/${id}/source`)
  if (!response.ok) throw new Error('验证依据出处读取失败')
  return await response.json()
}

export async function loadMethodVerifications(
  methodId: number,
): Promise<MethodVerificationOverview> {
  const response = await request(`/api/method/${methodId}/verifications`)
  if (!response.ok) throw new Error('方法验证依据读取失败')
  return await response.json()
}

export async function correctScope(
  methodId: number,
  适用范围: string,
  operator = '',
): Promise<ActionResult> {
  const response = await request(`/api/method/${methodId}/scope`, {
    method: 'POST',
    body: JSON.stringify({ 适用范围, operator }),
  })
  return await response.json()
}

export async function adoptValidation(
  methodId: number,
  validationId: number,
  operator = '',
): Promise<ActionResult> {
  const response = await request(`/api/method/${methodId}/adoptions`, {
    method: 'POST',
    body: JSON.stringify({ validation_id: validationId, operator }),
  })
  return await response.json()
}

export async function verifyAdoption(
  methodId: number,
  validationId: number,
  lineNumber: number,
  operator = '',
): Promise<ActionResult> {
  const response = await request(
    `/api/method/${methodId}/adoptions/${validationId}/verify`,
    { method: 'POST', body: JSON.stringify({ line_number: lineNumber, operator }) },
  )
  return await response.json()
}

export type { AdoptionRow, ImportPreview, MethodVerificationOverview }
