<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button
          v-if="meta.manualCreate !== false"
          class="btn primary"
          data-testid="open-create"
          type="button"
          @click="openCreate"
        >
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div v-if="meta.importPanel" class="import-panel" data-testid="import-panel">
      <div class="import-head">
        <div>
          <strong>从审批完成的复核资料导入离线标注</strong>
          <p class="page-desc">
            同一个离线文件按字节只写入一次；只有依据有效且核对一致的采用行进入验收，冲突行保留原值供重审。
          </p>
        </div>
        <div class="page-actions">
          <button class="btn" data-testid="accept-all" type="button" :disabled="accepting" @click="acceptAll()">
            {{ accepting ? '验收中…' : '发起训练样本验收' }}
          </button>
        </div>
      </div>
      <form class="import-form" @submit.prevent="submitImport">
        <label class="filter-item">
          <span>离线标注文件（CSV / JSON）</span>
          <input
            ref="fileInput"
            data-testid="import-file"
            type="file"
            accept=".csv,.json,text/csv,application/json"
            @change="pickFile"
          />
        </label>
        <label class="filter-item">
          <span>来源复核编号</span>
          <input v-model="importSourceReview" data-testid="import-source-review" placeholder="如 REVI-0003（须已确认）" />
        </label>
        <label class="filter-item">
          <span>导入人</span>
          <input v-model="importOperator" data-testid="import-operator" placeholder="经办人" />
        </label>
        <button class="btn primary" data-testid="submit-import" type="submit" :disabled="importing">
          {{ importing ? '导入中…' : '导入文件' }}
        </button>
      </form>
      <p v-if="importMessage" class="import-message" data-testid="import-message">{{ importMessage }}</p>
      <table v-if="importSummary" class="data-table import-summary">
        <thead>
          <tr><th>行数</th><th>采用行数</th><th>待接续行数</th><th>冲突行数</th></tr>
        </thead>
        <tbody>
          <tr>
            <td>{{ importSummary['行数'] }}</td>
            <td>{{ importSummary['采用行数'] }}</td>
            <td>{{ importSummary['待接续行数'] }}</td>
            <td>{{ importSummary['冲突行数'] }}</td>
          </tr>
        </tbody>
      </table>
      <div v-if="batchHistory.length" class="batch-history">
        <span>最近导入批次：</span>
        <button
          v-for="batch in batchHistory"
          :key="String(batch.id)"
          class="link"
          type="button"
          :data-testid="`batch-${batch.id}`"
          @click="focusBatch(batch)"
        >
          {{ batch['批次编号'] }}（采用 {{ batch['采用行数'] ?? 0 }} / 待接续 {{ batch['待接续行数'] ?? 0 }} / 冲突 {{ batch['冲突行数'] ?? 0 }}）
        </button>
      </div>
    </div>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <label v-if="meta.key === 'train_data'" class="filter-item">
        <span>来源批次</span>
        <input v-model="filters['来源批次']" data-testid="filter-来源批次" placeholder="按来源批次检索" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in tableFields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in tableFields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <button
              v-if="meta.key === 'feedback' && Number(row['引用行数'] ?? 0) > 0"
              class="link"
              type="button"
              :data-testid="`evidence-${row.id}`"
              @click="openEvidence(row)"
            >
              查看依据
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="tableFields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="evidence" class="modal-backdrop" data-testid="evidence-modal">
      <div class="modal evidence-modal">
        <h3>纠错 {{ evidence.feedback['纠错编号'] }} 的依据重审</h3>
        <p class="page-desc">
          文件行 {{ evidence.summary['引用行数'] }} 条，一致 {{ evidence.summary['一致行数'] }} 条，冲突 {{ evidence.summary['冲突行数'] }} 条。
          在线确认与文件旧值并列展示，冲突行不自动采用。
        </p>
        <table v-for="row in evidence.file_rows" :key="String(row.file_row.id)" class="data-table evidence-table">
          <tbody>
            <tr><th colspan="2" :class="row.consistent ? 'ok-cell' : 'conflict-cell'">
              {{ row.consistent ? '核对一致' : '核对不一致' }} · {{ row.current_state }}
            </th></tr>
            <tr><th>离线文件行</th><td>
              合同 {{ row.file_row['合同编号'] }} / 条款 {{ row.file_row['条款编号'] }} / 片段 {{ row.file_row['片段版本'] }}<br />
              原文：{{ row.file_row['条款原文'] }}<br />
              标注：{{ row.file_row['标注结果'] }}（旧值 {{ row.file_row['旧标注结果'] ?? '—' }}）
            </td></tr>
            <tr><th>在线确认</th><td>
              合同 {{ row.online_confirmation['合同编号'] ?? '—' }} / 条款 {{ row.online_confirmation['条款编号'] ?? '—' }} / 片段 {{ row.online_confirmation['片段版本'] ?? '—' }}<br />
              原文：{{ row.online_confirmation['条款原文'] ?? '—' }}<br />
              正确结果：{{ row.online_confirmation['正确结果'] }}（{{ row.online_confirmation['status'] }}）
            </td></tr>
            <tr><th>差异</th><td>{{ row.differences.join('；') || '无' }}</td></tr>
          </tbody>
        </table>
        <div class="page-actions">
          <button class="btn" type="button" @click="evidence = null">关闭</button>
        </div>
      </div>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  acceptTrainData,
  createEntry,
  downloadEntries,
  importOfflineLabels,
  listEntries,
  loadFeedbackEvidence,
  loadSourceRows,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'
import type { EvidenceResult } from '@/api/backend-service'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const tableFields = meta.fields
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter(
      (row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1]),
    ).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

const batchHistory = ref<EntryRow[]>([])
const fileInput = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const importSourceReview = ref('')
const importOperator = ref('')
const importing = ref(false)
const accepting = ref(false)
const importMessage = ref('')
const importSummary = ref<Record<string, number> | null>(null)
const evidence = ref<EvidenceResult | null>(null)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

function pickFile(event: Event) {
  const input = event.target as HTMLInputElement
  selectedFile.value = input.files?.[0] ?? null
}

async function submitImport() {
  importMessage.value = ''
  importSummary.value = null
  if (!selectedFile.value) {
    importMessage.value = '请选择离线标注文件'
    return
  }
  importing.value = true
  try {
    const result = await importOfflineLabels(selectedFile.value, importSourceReview.value, importOperator.value)
    importMessage.value = result.message
    if (result.ok) {
      importSummary.value = result.entry?.summary ?? null
      if (selectedFile.value && fileInput.value) {
        fileInput.value.value = ''
        selectedFile.value = null
      }
      await loadBatchHistory()
      await reload()
    }
  } catch (error) {
    importMessage.value = error instanceof Error ? error.message : '导入失败'
  } finally {
    importing.value = false
  }
}

async function acceptAll(batchNumber?: string) {
  accepting.value = true
  importMessage.value = ''
  try {
    const result = await acceptTrainData(batchNumber)
    importMessage.value = result.message
    importSummary.value = (result.entry?.summary as Record<string, number> | undefined) ?? null
    await reload()
  } catch (error) {
    importMessage.value = error instanceof Error ? error.message : '验收失败'
  } finally {
    accepting.value = false
  }
}

async function loadBatchHistory() {
  if (meta.key !== 'train_data') return
  try {
    const payload = await listEntries('import_batch', {})
    batchHistory.value = payload.items
  } catch {
    batchHistory.value = []
  }
}

async function focusBatch(batch: EntryRow) {
  const number = String(batch['批次编号'] ?? '')
  filters.value = { 来源批次: number }
  await reload()
  await acceptAll(number)
}

async function openEvidence(row: EntryRow) {
  errorMessage.value = ''
  try {
    evidence.value = await loadFeedbackEvidence(Number(row.id))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '依据读取失败'
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(async () => {
  await reload()
  await loadBatchHistory()
})
</script>
<style scoped>
.import-panel {
  border: 1px solid var(--border);
  background: #fff;
  border-radius: 10px;
  padding: 14px;
  margin: 0 0 16px;
}
.import-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  align-items: flex-start;
}
.import-form {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
  margin-top: 12px;
}
.import-message {
  margin: 10px 0 0;
  font-size: 13px;
  color: #163e32;
}
.import-summary {
  margin-top: 10px;
  max-width: 520px;
}
.batch-history {
  margin-top: 10px;
  font-size: 12px;
  color: var(--muted);
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
}
.evidence-modal {
  width: min(820px, 100%);
}
.evidence-table {
  margin-bottom: 12px;
}
.evidence-table th {
  width: 110px;
  background: #f6f8fb;
}
.ok-cell { color: #175849; }
.conflict-cell { color: #b42318; }
</style>
