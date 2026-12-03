/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
  /** 登记时的必填字段；缺省取前三个展示字段。 */
  requiredFields?: string[]
  /** 是否支持 CSV 核对单导入（目前仅方法验证）。 */
  importEnabled?: boolean
}

export type ImportRow = {
  原文件行号: number
  数据行号: number
  原文件: string
  原文件标识?: string
  方法编号: string
  导入方法版本: string
  当前方法版本: string
  当前适用范围: string
  回收率原值: string
  回收率数值: number | null
  适用性: string
  适用性原因: string
  判定方法版本: string
  判定范围: string
  查重结果: string
  已有验证记录id?: number | null
  写入结果: string
  验证记录id?: number
}

export type ImportPreview = {
  已识别: boolean
  已导入: boolean
  错误?: string
  提示?: string
  写入结果?: string
  文件名?: string
  原文件标识?: string
  文件指纹?: string
  批次编号?: string
  默认方法编号?: string
  行: ImportRow[]
  统计: {
    数据行?: number
    新行?: number
    重复行?: number
    适用?: number
    不适用?: number
  }
}

export type VerificationRow = {
  验证记录id: number
  验证记录编号: string
  方法编号: string
  所属方法版本: string
  导入状态: string
  原文件: string
  原文件标识: string
  原文件行号: number
  数据行号: number
  回收率原值: string
  回收率数值: number | null
  采用状态: string
  采用版本: string
  采用人: string
  采用时间: string
  核销状态: string
  核销行号: number | null
  退件原因: string
  需重新签收原因?: string
}

export type AdoptionRow = {
  验证记录编号: string
  验证记录id: number
  所属方法编号: string
  所属方法版本: string
  适用范围: string
  原文件: string
  原文件标识: string
  原文件行号: number
  数据行号: number
  回收率原值: string
  回收率数值: number | null
  采用人: string
  采用时间: string
  核销状态: string
  核销人: string
  核销时间: string
  核销行号: number | null
}

export type MethodVerificationOverview = {
  method: EntryRow
  方法版本: string
  适用范围: string
  可采用验证记录: VerificationRow[]
  待签收验证记录: VerificationRow[]
  需重新签收: VerificationRow[]
  采用验证记录: VerificationRow[]
  采用清单: AdoptionRow[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}
