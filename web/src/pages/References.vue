<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { get, send, label, time, type Schema, type Query } from '../api'
import { useRequest, useAction } from '../useRequest'
import RequestState from '../components/RequestState.vue'
import Pager from '../components/Pager.vue'
const filters = reactive({ reference_type: '', external_id: '', display_name: '', status: '' })
let applied: Query = {}
const page = ref(1)
const { data, loading, error, reload } = useRequest(() =>
  get<Schema['Page_ReferenceView_']>('/references', { ...applied, page: page.value }),
)
const { busy, error: actionError, message, run } = useAction()
function referenceStatus(value: string) {
  return value === 'active' ? '有效' : label(value)
}
const editing = ref<string | null>(null)
const form = reactive<Schema['ReferenceCreate']>({
  reference_type: 'hero',
  external_id: '',
  display_name: '',
  source: '',
  source_version: 'unknown',
  status: 'unverified',
})
function reset() {
  editing.value = null
  Object.assign(form, {
    reference_type: 'hero',
    external_id: '',
    display_name: '',
    source: '',
    source_version: 'unknown',
    status: 'unverified',
  })
}
function edit(item: Schema['ReferenceView']) {
  editing.value = item.id
  Object.assign(form, {
    reference_type: item.reference_type,
    external_id: item.external_id,
    display_name: item.display_name,
    source: item.source,
    source_version: item.source_version,
    status: item.status,
  })
}
function search() {
  applied = { ...filters }
  page.value = 1
  void reload()
}
// 常规编号段：武将以 1 开头（100xxx/130xxx/140xxx），战法以 2/3 开头（200xxx/3xxxxx）。
const typeMismatch = computed(() => {
  if (editing.value) return ''
  const id = form.external_id.trim()
  if (!/^\d+$/.test(id)) return ''
  if (form.reference_type === 'hero' && /^[23]/.test(id))
    return '该 ID 以 2/3 开头，通常是战法编号；若这是战法，请把类型改为「战法」。'
  if (form.reference_type === 'skill' && id.startsWith('1'))
    return '该 ID 以 1 开头，通常是武将编号；若这是武将，请把类型改为「武将」。'
  return ''
})
function turn(value: number) {
  page.value = value
  void reload()
}
function save() {
  return run(async () => {
    if (editing.value) {
      const body: Schema['ReferenceUpdate'] = {
        display_name: form.display_name,
        source_version: form.source_version,
        status: form.status,
      }
      await send(`/references/${editing.value}`, body, 'PATCH')
    } else await send('/references', form)
    message.value = '资料已保存。'
    reset()
    await reload()
  })
}

type ReferenceType = 'hero' | 'skill' | 'other'
interface ImportItem {
  reference_type: ReferenceType
  external_id: string
  display_name: string
}
interface ImportResult {
  total: number
  inserted: number
  reactivated: number
  skipped_duplicate: number
  skipped_conflict: number
  conflicts: {
    reference_type: string
    external_id: string
    existing_name: string
    imported_name: string
  }[]
}
const types: ReferenceType[] = ['hero', 'skill', 'other']
const importForm = reactive({
  default_type: 'hero' as ReferenceType,
  source: '',
  source_version: '',
  status: 'active' as 'active' | 'unverified',
})
const importText = ref('')
const importResult = ref<ImportResult | null>(null)
const parseError = ref('')
const {
  busy: importBusy,
  error: importError,
  message: importMessage,
  run: runImportAction,
} = useAction()

function addLine(type: string, external_id: string, display_name: string, items: ImportItem[]) {
  const normalized = type || importForm.default_type
  if (!types.includes(normalized as ReferenceType)) {
    throw new Error(`第 ${items.length + 1} 条类型无效：${normalized}（只支持 武将/战法/其他）`)
  }
  if (!external_id || !display_name) throw new Error(`第 ${items.length + 1} 条缺少 ID 或名称`)
  items.push({
    reference_type: normalized as ReferenceType,
    external_id: external_id.trim(),
    display_name: display_name.trim(),
  })
}
function parseImport(): ImportItem[] {
  const text = importText.value.trim()
  if (!text) throw new Error('请粘贴要导入的资料内容')
  const items: ImportItem[] = []
  if (text.startsWith('[')) {
    let parsed: unknown
    try {
      parsed = JSON.parse(text)
    } catch {
      throw new Error('JSON 格式无法解析，请检查逗号和引号')
    }
    if (!Array.isArray(parsed)) throw new Error('JSON 顶层必须是数组')
    for (let index = 0; index < parsed.length; index += 1) {
      const entry = parsed[index]
      if (Array.isArray(entry))
        addLine(String(entry[0] ?? ''), String(entry[1] ?? ''), String(entry[2] ?? ''), items)
      else if (entry && typeof entry === 'object')
        addLine(
          String((entry as Record<string, unknown>).reference_type ?? ''),
          String((entry as Record<string, unknown>).external_id ?? ''),
          String((entry as Record<string, unknown>).display_name ?? ''),
          items,
        )
      else throw new Error(`第 ${index + 1} 条既不是数组也不是对象`)
    }
  } else {
    const lines = text.split(/\r?\n/)
    for (let index = 0; index < lines.length; index += 1) {
      const line = lines[index].trim()
      if (!line || line.startsWith('#')) continue
      const parts = line.split(/[\t,]/).map((part) => part.trim())
      if (parts.length === 2) addLine('', parts[0], parts[1], items)
      else if (parts.length === 3) addLine(parts[0], parts[1], parts[2], items)
      else throw new Error(`第 ${index + 1} 行「${line}」应为 类型,ID,名称 或 ID,名称`)
    }
  }
  if (!items.length) throw new Error('没有解析出可导入的条目')
  if (items.length > 5000) throw new Error('单次最多导入 5000 条')
  return items
}
function runImport() {
  return runImportAction(async () => {
    parseError.value = ''
    importResult.value = null
    let items: ImportItem[]
    try {
      items = parseImport()
    } catch (error) {
      parseError.value = error instanceof Error ? error.message : '内容解析失败'
      return
    }
    importResult.value = await send<ImportResult>('/references/import', {
      items,
      source: importForm.source,
      source_version: importForm.source_version,
      status: importForm.status,
    })
    importMessage.value = `批量导入完成：新增 ${importResult.value.inserted} 条。`
    importText.value = ''
    await reload()
  })
}
</script>
<template>
  <section>
    <h2>资料映射</h2>
    <form class="filters" @submit.prevent="search">
      <label
        >类型<select v-model="filters.reference_type">
          <option value="">全部</option>
          <option value="hero">武将</option>
          <option value="skill">战法</option>
          <option value="other">其他</option>
        </select></label
      ><label>原始 ID<input v-model="filters.external_id" /></label
      ><label>名称<input v-model="filters.display_name" placeholder="支持模糊匹配" /></label
      ><label
        >状态<select v-model="filters.status">
          <option value="">全部</option>
          <option v-for="item in ['active', 'unverified', 'deprecated']" :key="item" :value="item">
            {{ referenceStatus(item) }}
          </option>
        </select></label
      ><button :disabled="loading">查询</button>
    </form>
    <RequestState :loading="loading" :error="error" :empty="data?.items.length === 0" />
    <template v-if="data"
      ><div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>类型</th>
              <th>原始 ID</th>
              <th>名称</th>
              <th>来源 / 版本</th>
              <th>状态</th>
              <th>更新</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in data.items" :key="item.id">
              <td>{{ label(item.reference_type) }}</td>
              <td>{{ item.external_id }}</td>
              <td>{{ item.display_name }}</td>
              <td>{{ item.source }} / {{ item.source_version }}</td>
              <td>{{ referenceStatus(item.status) }}</td>
              <td>{{ time(item.updated_at) }}</td>
              <td><button @click="edit(item)">编辑</button></td>
            </tr>
          </tbody>
        </table>
      </div>
      <Pager
        :page="data.page"
        :page-size="data.page_size"
        :total="data.total"
        :loading="loading"
        @change="turn"
    /></template>
  </section>
  <section>
    <h2>{{ editing ? '编辑资料' : '新增资料' }}</h2>
    <p class="muted">只有“有效”状态的映射参与战报名称展示；待核实资料仍显示原始 ID。</p>
    <form @submit.prevent="save">
      <fieldset :disabled="busy">
        <div class="filters">
          <label
            >类型<select v-model="form.reference_type" :disabled="!!editing">
              <option value="hero">武将</option>
              <option value="skill">战法</option>
              <option value="other">其他</option>
            </select></label
          ><label
            >原始 ID<input
              v-model="form.external_id"
              required
              maxlength="64"
              :disabled="!!editing" /></label
          ><label>名称<input v-model="form.display_name" required maxlength="128" /></label
          ><label
            >来源<input
              v-model="form.source"
              required
              maxlength="128"
              :disabled="!!editing" /></label
          ><label>来源版本<input v-model="form.source_version" required maxlength="64" /></label
          ><label
            >状态<select v-model="form.status">
              <option value="unverified">待核实</option>
              <option value="active">有效</option>
              <option value="deprecated">已停用</option>
            </select></label
          ><button>保存资料</button
          ><button v-if="editing" type="button" @click="reset">取消编辑</button>
        </div>
      </fieldset>
    </form>
    <p v-if="typeMismatch" class="error" role="alert">{{ typeMismatch }}</p>
    <p v-if="actionError" class="error" role="alert">{{ actionError }}</p>
    <p v-if="message" class="success" role="status">{{ message }}</p>
  </section>
  <section>
    <h2>批量导入</h2>
    <p class="muted">
      每行一条：<code>类型,ID,名称</code>（类型可省略，用下方默认类型）或
      <code>ID,名称</code>；也支持 JSON 数组。同 ID
      同名自动跳过，与已有有效名称不同则按冲突跳过并在下方列出。
    </p>
    <form @submit.prevent="runImport">
      <fieldset :disabled="importBusy">
        <div class="filters">
          <label
            >默认类型<select v-model="importForm.default_type">
              <option value="hero">武将</option>
              <option value="skill">战法</option>
              <option value="other">其他</option>
            </select></label
          ><label
            >来源<input
              v-model="importForm.source"
              required
              maxlength="128"
              placeholder="例如：社区武将字典" /></label
          ><label
            >来源版本<input
              v-model="importForm.source_version"
              required
              maxlength="64"
              placeholder="例如：2026.11" /></label
          ><label
            >导入状态<select v-model="importForm.status">
              <option value="active">有效</option>
              <option value="unverified">待核实</option>
            </select></label
          >
        </div>
        <label
          >资料内容<textarea
            v-model="importText"
            rows="8"
            style="width: 100%"
            placeholder='hero,130498,王双&#10;130498,王双&#10;skill,200992,疑城&#10;或 [{"reference_type":"hero","external_id":"130498","display_name":"王双"}]'
          />
        </label>
        <button>导入资料</button>
      </fieldset>
    </form>
    <template v-if="importResult">
      <p class="success" role="status">
        共 {{ importResult.total }} 条：新增 {{ importResult.inserted }}、重新启用
        {{ importResult.reactivated }}、同名跳过 {{ importResult.skipped_duplicate }}、冲突跳过
        {{ importResult.skipped_conflict }}。
      </p>
      <div v-if="importResult.conflicts.length" class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>类型</th>
              <th>原始 ID</th>
              <th>已有名称</th>
              <th>导入名称</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in importResult.conflicts" :key="row.reference_type + row.external_id">
              <td>{{ label(row.reference_type) }}</td>
              <td>{{ row.external_id }}</td>
              <td>{{ row.existing_name }}</td>
              <td>{{ row.imported_name }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
    <p v-if="parseError" class="error" role="alert">{{ parseError }}</p>
    <p v-if="importError" class="error" role="alert">{{ importError }}</p>
    <p v-if="importMessage" class="success" role="status">{{ importMessage }}</p>
  </section>
</template>
