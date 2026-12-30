<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'
import { send, type Schema } from '../api'
import { useAction } from '../useRequest'
import ScreenshotInput from './ScreenshotInput.vue'

const props = defineProps<{
  battle: Schema['BattleDetail']
  preferredSide?: 'attack' | 'defend'
}>()
const emit = defineEmits<{ saved: [] }>()
type Configuration = Schema['BattleConfigurationConfirmation']
type HeroConfirmation = Schema['BattleHeroConfirmation']
type TextField = 'hero_name' | 'treasure_name' | 'troop_type' | 'skill_1' | 'skill_2' | 'skill_3'
const fields: { key: TextField; label: string }[] = [
  { key: 'hero_name', label: '武将中文名' },
  { key: 'treasure_name', label: '宝物' },
  { key: 'troop_type', label: '兵种' },
  { key: 'skill_1', label: '战法 1 名称' },
  { key: 'skill_2', label: '战法 2 名称' },
  { key: 'skill_3', label: '战法 3 名称' },
]
const open = ref(false)
const screenshot = shallowRef<Schema['ScreenshotPreview'] | null>(null)
const sideCode = ref<Configuration['side_code']>()
const selectedHero = ref('')
const nickname = ref('')
const heroes = ref<Record<string, HeroConfirmation>>({})
const target = ref<TextField | 'nickname' | null>(null)
const confirmed = ref(false)
const { run, busy, error, message } = useAction()
const side = computed(() => props.battle.sides.find((item) => item.side_code === sideCode.value))
const hero = computed(() => side.value?.heroes.find((item) => item.id === selectedHero.value))
const draft = computed(() => heroes.value[selectedHero.value])
const updatedHeroes = computed(() =>
  Object.values(heroes.value).flatMap((entry) => {
    const normalized: HeroConfirmation = { hero_id: entry.hero_id }
    for (const { key } of fields) {
      const value = entry[key]?.trim()
      if (value) normalized[key] = value
    }
    if (entry.position) normalized.position = entry.position
    return Object.keys(normalized).length > 1 ? [normalized] : []
  }),
)
const positions = { camp: '大营', center: '中军', vanguard: '前锋' }
const positionNames = ['大营', '中军', '前锋']
function positionLabel(positionNo: number) {
  return positionNames[positionNo - 1] ?? `序号 ${positionNo}`
}

function resetSide() {
  nickname.value = ''
  heroes.value = Object.fromEntries(
    (side.value?.heroes ?? []).map((item) => [item.id, { hero_id: item.id }]),
  )
  selectedHero.value = side.value?.heroes[0]?.id ?? ''
  target.value = side.value?.player_name ? null : 'nickname'
  confirmed.value = false
}

function setScreenshot(result: Schema['ScreenshotPreview'] | null) {
  screenshot.value = result
  resetSide()
}

function recorded(field: TextField) {
  if (!hero.value) return null
  if (field === 'hero_name') return hero.value.hero_name
  if (field === 'treasure_name' || field === 'troop_type')
    return hero.value.screenshot_configuration?.[field]
  const skill = hero.value.skills.find((item) => item.slot_no === Number(field.slice(-1)))
  return skill?.slot_status === 'confirmed_empty'
    ? '已确认空槽'
    : (skill?.skill_name ?? hero.value.screenshot_configuration?.[field])
}

function applyLine(line: string) {
  if (target.value === 'nickname' && !side.value?.player_name) nickname.value = line.slice(0, 128)
  else if (target.value && target.value !== 'nickname' && draft.value && !recorded(target.value))
    draft.value[target.value] = line
      .replace(/(?<=\p{Script=Han})\s+(?=\p{Script=Han})/gu, '')
      .slice(0, 128)
  confirmed.value = false
}

function toggle() {
  open.value = !open.value
  if (open.value) {
    sideCode.value = props.battle.sides.some((item) => item.side_code === props.preferredSide)
      ? props.preferredSide
      : props.battle.sides[0]?.side_code
  }
  setScreenshot(null)
}

function updateNickname(event: Event) {
  nickname.value = (event.currentTarget as HTMLInputElement).value
  confirmed.value = false
}

function save() {
  return run(async () => {
    if (!sideCode.value || !screenshot.value || !confirmed.value) return
    const body: Configuration = {
      side_code: sideCode.value,
      player_name: nickname.value.trim() || null,
      heroes: updatedHeroes.value,
      image_sha256: screenshot.value.image_sha256,
      ocr_version: screenshot.value.ocr_version,
      confirm: true,
    }
    await send<Schema['BattleDetail']>(`/battles/${props.battle.id}/screenshot-configuration`, body)
    toggle()
    message.value = '战报配置已保存'
    emit('saved')
  })
}
</script>

<template>
  <div v-if="battle.sides.length">
    <button type="button" :disabled="busy" @click="toggle">
      {{ open ? '收起截图补录' : '从截图补录昵称与配置' }}
    </button>
    <div v-if="open">
      <ScreenshotInput :disabled="busy" @screenshot="setScreenshot" @line="applyLine" />
      <form v-if="screenshot" @submit.prevent="save">
        <div class="filters">
          <label
            >要补录的阵营
            <select v-model="sideCode" :disabled="busy" @change="resetSide">
              <option v-for="item in battle.sides" :key="item.id" :value="item.side_code">
                {{ item.side_code === 'attack' ? '进攻方' : '防守方' }} ·
                {{ item.player_name ?? '昵称未知' }}
              </option>
            </select>
          </label>
          <label
            >玩家昵称
            <input
              :value="side?.player_name ?? nickname"
              maxlength="128"
              :readonly="!!side?.player_name"
              @focus="target = 'nickname'"
              @input="updateNickname"
            />
          </label>
          <label v-if="side?.heroes.length"
            >要补录的武将
            <select v-model="selectedHero" :disabled="busy" @change="target = null">
              <option v-for="item in side.heroes" :key="item.id" :value="item.id">
                {{ item.hero_name ?? item.hero_ref }} · ID {{ item.hero_ref }} · 站位
                {{ positionLabel(item.position_no) }}
              </option>
            </select>
          </label>
        </div>
        <p v-if="hero && draft">核对当前武将所在阵营、编号或已知战法，再填入截图文字。</p>
        <div v-if="hero && draft" class="filters">
          <label v-for="field in fields" :key="field.key">
            {{ field.label }}{{ target === field.key ? '（填入位置）' : '' }}
            <input v-if="recorded(field.key)" :value="recorded(field.key)" readonly />
            <input
              v-else
              v-model="draft[field.key]"
              maxlength="128"
              @focus="target = field.key"
              @input="confirmed = false"
            />
          </label>
          <label
            >站位
            <input
              v-if="hero.screenshot_configuration?.position"
              :value="positions[hero.screenshot_configuration.position]"
              readonly
            />
            <select v-else v-model="draft.position" aria-label="站位" @change="confirmed = false">
              <option :value="undefined">保持未知</option>
              <option v-for="(label, value) in positions" :key="value" :value="value">
                {{ label }}
              </option>
            </select>
          </label>
        </div>
        <div class="actions">
          <label class="check"
            ><input v-model="confirmed" type="checkbox" /> 已核对战报
            {{ battle.battle_key }}、阵营和武将</label
          >
          <button :disabled="busy || !confirmed || !(nickname.trim() || updatedHeroes.length)">
            保存战报配置
          </button>
        </div>
      </form>
    </div>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="message" class="success" role="status">{{ message }}</p>
  </div>
</template>
