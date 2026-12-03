<template>
  <section class="import-panel" :data-testid="`import-panel`">
    <header class="panel-head">
      <div>
        <h3>回收率核对单导入（试录）</h3>
        <p class="panel-desc">
          先试录核对，检查行号、解析值和适用性；确认导入后每条原文件行落成一条待确认验证记录，
          方法页只有在签收之后才能采用。
        </p>
      </div>
    </header>

    <div class="import-controls">
      <label class="import-field">
        <span>核对单文件（CSV）</span>
        <input
          ref="fileInput"
          type="file"
          accept=".csv,.txt,text/csv"
          data-testid="import-file"
          @change="onFileChange"
        />
      </label>
      <label class="import-field">
        <span>默认方法编号（表中缺列时使用）</span>
        <input v-model="methodNumber" data-testid="import-method" placeholder="如 M7" />
      </label>
      <div class="page-actions">
        <button
          class="btn"
          data-testid="import-preview"
          type="button"
          :disabled="!file || !!busy"
          @click="runPreview"
        >
          {{ busy === 'preview' ? '核对中…' : '试录预览' }}
        </button>
        <button
          class="btn primary"
          data-testid="import-commit"
          type="button"
          :disabled="!file || !!busy || !preview || !preview.已识别"
          @click="runCommit"
        >
          {{ busy === 'commit' ? '导入中…' : '确认导入' }}
        </button>
      </div>
    </div>

    <p v-if="message" class="import-message" :class="{ 'error-text': messageIsError }" data-testid="import-message">
      {{ message }}
    </p>

    <template v-if="preview">
      <p class="import-summary" data-testid="import-summary">
        <span v-if="preview.错误" class="error-text">{{ preview.错误 }}</span>
        <span v-else>
          原文件：{{ preview.文件名 }}（指纹 {{ preview.文件指纹 }}） ｜ 数据行
          {{ preview.统计.数据行 }}，新行 {{ preview.统计.新行 }}，重复行
          {{ preview.统计.重复行 }}，适用 {{ preview.统计.适用 }}，不适用
          {{ preview.统计.不适用 }}
        </span>
      </p>
      <div class="table-scroll">
        <table class="data-table import-table">
          <thead>
            <tr>
              <th>原文件行号</th>
              <th>数据行号</th>
              <th>方法编号</th>
              <th>回收率原值</th>
              <th>解析数值</th>
              <th>适用性</th>
              <th>判定版本 / 范围</th>
              <th>查重</th>
              <th>处理结果</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in preview.行"
              :key="`${row.原文件行号}-${row.查重结果}`"
              :data-testid="`import-row-${row.原文件行号}`"
              :data-line="row.原文件行号"
            >
              <td>第 {{ row.原文件行号 }} 行</td>
              <td>{{ row.数据行号 }}</td>
              <td>{{ row.方法编号 || '—' }}</td>
              <td>{{ row.回收率原值 || '（空）' }}</td>
              <td>{{ row.回收率数值 ?? '无法解析' }}</td>
              <td :class="{ 'error-text': row.适用性 !== '适用' }">
                {{ row.适用性 }}
                <small v-if="row.适用性原因">（{{ row.适用性原因 }}）</small>
              </td>
              <td>{{ row.判定方法版本 || '—' }} / {{ row.判定范围 || '—' }}</td>
              <td>{{ row.查重结果 }}</td>
              <td>{{ row.写入结果 }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="preview.提示" class="panel-desc" data-testid="import-hint">{{ preview.提示 }}</p>
    </template>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'

import { commitImport, previewImport } from '@/api/backend-service'
import type { ImportPreview } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const emit = defineEmits<{ (event: 'imported', payload: ImportPreview): void }>()

const fileInput = ref<HTMLInputElement | null>(null)
const file = ref<File | null>(null)
const methodNumber = ref('')
const preview = ref<ImportPreview | null>(null)
const message = ref('')
const messageIsError = ref(false)
const busy = ref<'' | 'preview' | 'commit'>('')

function onFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  file.value = target.files?.[0] ?? null
  preview.value = null
  message.value = ''
}

function fail(error: unknown, fallback: string) {
  message.value = error instanceof Error ? error.message : fallback
  messageIsError.value = true
}

async function runPreview() {
  if (!file.value) return
  busy.value = 'preview'
  message.value = ''
  try {
    preview.value = await previewImport(file.value, methodNumber.value.trim())
    const stats = preview.value.统计
    message.value = preview.value.已识别
      ? `试录完成：${stats.数据行} 行，其中适用 ${stats.适用} 行、不适用 ${stats.不适用} 行；尚未落库`
      : preview.value.错误 ?? '核对单无法识别'
    messageIsError.value = !preview.value.已识别
  } catch (error) {
    fail(error, '试录失败')
  } finally {
    busy.value = ''
  }
}

async function runCommit() {
  if (!file.value) return
  busy.value = 'commit'
  message.value = ''
  try {
    preview.value = await commitImport(file.value, methodNumber.value.trim())
    const written = preview.value.行.filter((row) => row.验证记录id)
    message.value = preview.value.写入结果
      ? preview.value.写入结果
      : written.length
        ? `已导入 ${written.length} 行，可在方法页核验后采用`
        : '没有新增验证记录'
    messageIsError.value = false
    emit('imported', preview.value)
  } catch (error) {
    fail(error, '导入失败')
  } finally {
    busy.value = ''
  }
}
</script>
