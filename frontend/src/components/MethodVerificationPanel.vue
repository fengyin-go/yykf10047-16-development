<template>
  <section class="verify-panel" data-testid="method-verify-panel">
    <header class="panel-head">
      <div>
        <h3>验证依据（{{ method.方法编号 }} · {{ overview.方法版本 }} · 范围 {{ overview.适用范围 }}）</h3>
        <p class="panel-desc">
          只有「已签收」且按当前版本/范围判定的验证行才能采用；范围更正后旧签收标志失效，需要重新签收。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" type="button" data-testid="adopt-selected" :disabled="!selectedId || busy" @click="adopt">
          采用选中的验证行
        </button>
      </div>
    </header>

    <p v-if="message" :class="{ 'error-text': messageIsError }" data-testid="verify-message">{{ message }}</p>

    <div class="verify-summary">
      <div class="verify-block">
        <h4>可采用（{{ overview.可采用验证记录.length }}）</h4>
        <ul v-if="overview.可采用验证记录.length" class="verify-list" data-testid="adoptable-list">
          <li v-for="row in overview.可采用验证记录" :key="row.验证记录id" :data-testid="`adoptable-${row.验证记录id}`">
            <label>
              <input v-model="selectedId" type="radio" :value="row.验证记录id" />
              第 {{ row.原文件行号 }} 行 · 回收率 {{ row.回收率原值 }}（{{ row.回收率数值 }}）·
              {{ row.所属方法版本 }} 判定通过
            </label>
          </li>
        </ul>
        <p v-else class="panel-desc" data-testid="adoptable-empty">当前没有已签收且适用的验证行</p>
      </div>

      <div class="verify-block">
        <h4>待签收 / 已退件（{{ overview.待签收验证记录.length }}）</h4>
        <ul v-if="overview.待签收验证记录.length" class="verify-list" data-testid="pending-list">
          <li v-for="row in overview.待签收验证记录" :key="row.验证记录id">
            <span :data-testid="`pending-${row.验证记录id}`">
              第 {{ row.原文件行号 }} 行 · 回收率 {{ row.回收率原值 }}（{{ row.导入状态 }}）
            </span>
            <button class="link" type="button" :data-testid="`confirm-${row.验证记录id}`" @click="confirm(row)">
              签收
            </button>
          </li>
        </ul>
        <p v-else class="panel-desc">没有待签收的验证行</p>
      </div>

      <div class="verify-block">
        <h4>需重新签收（{{ overview.需重新签收.length }}）</h4>
        <ul v-if="overview.需重新签收.length" class="verify-list" data-testid="resign-list">
          <li v-for="row in overview.需重新签收" :key="row.验证记录id" class="error-text" :data-testid="`resign-${row.验证记录id}`">
            第 {{ row.原文件行号 }} 行：{{ row.需重新签收原因 }}
            <button class="link" type="button" @click="confirm(row)">重新签收</button>
          </li>
        </ul>
        <p v-else class="panel-desc">没有失效的签收标志</p>
      </div>
    </div>

    <div class="table-scroll">
      <table class="data-table" data-testid="adoption-table">
        <thead>
          <tr>
            <th>验证记录</th>
            <th>原文件行</th>
            <th>回收率（原值 / 数值）</th>
            <th>方法版本</th>
            <th>采用人</th>
            <th>核销</th>
            <th>核销操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in overview.采用清单" :key="row.验证记录编号" :data-testid="`adoption-${row.验证记录id}`">
            <td>{{ row.验证记录编号 }}</td>
            <td>{{ row.原文件 }} 第 {{ row.原文件行号 }} 行（数据第 {{ row.数据行号 }} 行）</td>
            <td>{{ row.回收率原值 }} / {{ row.回收率数值 }}</td>
            <td>{{ row.所属方法版本 }}（范围 {{ row.适用范围 }}）</td>
            <td>{{ row.采用人 || '—' }}</td>
            <td>{{ row.核销状态 }}{{ row.核销行号 ? `（第 ${row.核销行号} 行）` : '' }}</td>
            <td class="row-actions">
              <input
                v-if="row.核销状态 !== '已核销'"
                v-model="lineInputs[row.验证记录id]"
                class="line-input"
                type="number"
                min="1"
                :data-testid="`verify-line-${row.验证记录id}`"
                placeholder="签收行号"
              />
              <button
                v-if="row.核销状态 !== '已核销'"
                class="link"
                type="button"
                :data-testid="`verify-${row.验证记录id}`"
                @click="verify(row)"
              >
                核销
              </button>
            </td>
          </tr>
          <tr v-if="!overview.采用清单.length">
            <td colspan="7" class="empty-state">尚未采用任何验证记录</td>
          </tr>
        </tbody>
      </table>
    </div>

    <form class="scope-form" data-testid="scope-form" @submit.prevent="applyScope">
      <label class="import-field">
        <span>更正适用范围（会生成新的方法版本）</span>
        <input v-model="scopeText" data-testid="scope-input" placeholder="如 回收率 90–110" />
      </label>
      <button class="btn" type="submit" data-testid="scope-submit" :disabled="busy || !scopeText.trim()">
        更正范围
      </button>
    </form>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'

import {
  adoptValidation,
  confirmImport,
  correctScope,
  loadMethodVerifications,
  verifyAdoption,
} from '@/api/backend-service'
import type { AdoptionRow, EntryRow, MethodVerificationOverview, VerificationRow } from '@/data/types'

const props = defineProps<{ method: EntryRow; operator?: string }>()
const emit = defineEmits<{ (event: 'refresh'): void }>()

const overview = ref<MethodVerificationOverview>({
  method: props.method,
  方法版本: '',
  适用范围: '',
  可采用验证记录: [],
  待签收验证记录: [],
  需重新签收: [],
  采用验证记录: [],
  采用清单: [],
})
const selectedId = ref<number | null>(null)
const lineInputs = ref<Record<number, string>>({})
const scopeText = ref(String(props.method.适用范围 ?? ''))
const message = ref('')
const messageIsError = ref(false)
const busy = ref(false)

const methodId = computed(() => Number(props.method.id))

async function reload() {
  try {
    overview.value = await loadMethodVerifications(methodId.value)
    selectedId.value = null
  } catch (error) {
    report(error, '方法验证依据读取失败')
  }
}

function report(error: unknown, fallback: string) {
  message.value = error instanceof Error ? error.message : fallback
  messageIsError.value = true
}

function reportResult(result: { ok: boolean; message: string }) {
  message.value = result.message
  messageIsError.value = !result.ok
}

function notifyParent() {
  emit('refresh')
}

async function confirm(row: VerificationRow) {
  busy.value = true
  try {
    reportResult(await confirmImport(row.验证记录id, props.operator ?? ''))
    await reload()
    notifyParent()
  } catch (error) {
    report(error, '签收失败')
  } finally {
    busy.value = false
  }
}

async function adopt() {
  if (!selectedId.value) return
  busy.value = true
  try {
    reportResult(await adoptValidation(methodId.value, selectedId.value, props.operator ?? ''))
    await reload()
    notifyParent()
  } catch (error) {
    report(error, '采用失败')
  } finally {
    busy.value = false
  }
}

async function verify(row: AdoptionRow) {
  const typed = Number(lineInputs.value[row.验证记录id])
  const line = typed || row.原文件行号
  busy.value = true
  try {
    reportResult(await verifyAdoption(methodId.value, row.验证记录id, line, props.operator ?? ''))
    delete lineInputs.value[row.验证记录id]
    await reload()
    notifyParent()
  } catch (error) {
    report(error, '核销失败')
  } finally {
    busy.value = false
  }
}

async function applyScope() {
  busy.value = true
  try {
    reportResult(await correctScope(methodId.value, scopeText.value.trim(), props.operator ?? ''))
    await reload()
    notifyParent()
  } catch (error) {
    report(error, '适用范围更正失败')
  } finally {
    busy.value = false
  }
}

watch(() => props.method.id, () => { void reload() }, { immediate: true })
</script>
