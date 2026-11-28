<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'
import { get, send, time, type Schema } from '../api'
import Pager from '../components/Pager.vue'
import RequestState from '../components/RequestState.vue'
import ScreenshotInput from '../components/ScreenshotInput.vue'
import { useAction, useRequest } from '../useRequest'

type Page = Schema['Page_TeamObservationView_']
type InputHero = Schema['ObservedHero']
const positions = ['大营', '中军', '前锋']
const page = ref(1)
const { data, loading, error, reload } = useRequest(() =>
  get<Page>('/team-observations', { page: page.value }),
)
const action = useAction()
const screenshot = shallowRef<Schema['ScreenshotPreview'] | null>(null)
const rows = ref(blankHeroes())
const player = ref('')
const team = ref('')
const confirmed = ref(false)
const target = ref<string>('player')
const inputVersion = ref(0)
let submissionId = ''
let draftSeason: string | null = null

function blankHeroes() {
  return positions.map(() => ({
    name: '',
    level: null as number | null,
    skills: Array.from({ length: 3 }, () => ({ name: '', level: null as number | null })),
  }))
}

function setScreenshot(value: Schema['ScreenshotPreview'] | null) {
  screenshot.value = value
  if (value) {
    submissionId = crypto.randomUUID()
    draftSeason = data.value?.season?.status === 'active' ? data.value.season.id : null
  }
  rows.value = blankHeroes()
  player.value = team.value = ''
  target.value = 'player'
  confirmed.value = false
}

function applyLine(value: string) {
  const text = value.slice(0, 128)
  if (target.value === 'player') player.value = text
  else if (target.value === 'team') team.value = text
  else {
    const name = text.replace(/(?<=\p{Script=Han})\s+(?=\p{Script=Han})/gu, '')
    const [heroIndex, skillIndex] = target.value.split('-').map(Number)
    const hero = rows.value[heroIndex ?? -1]
    if (!hero) return
    if (skillIndex !== undefined) {
      const skill = hero.skills[skillIndex]
      if (skill) skill.name = name
    } else hero.name = name
  }
  confirmed.value = false
}

function readLevel(event: Event) {
  const value = (event.currentTarget as HTMLInputElement).valueAsNumber
  return Number.isNaN(value) ? null : value
}

const hasHero = computed(() => rows.value.some((hero) => hero.name.trim()))
const draftInvalid = computed(() =>
  rows.value.some(
    (hero) =>
      (!hero.name.trim() &&
        (hero.level !== null ||
          hero.skills.some((skill) => skill.name.trim() || skill.level !== null))) ||
      hero.skills.some((skill) => !skill.name.trim() && skill.level !== null),
  ),
)

function save() {
  return action.run(async () => {
    if (!screenshot.value || !confirmed.value || draftInvalid.value) return
    if (
      !draftSeason ||
      draftSeason !== data.value?.season?.id ||
      data.value.season.status !== 'active'
    )
      throw new Error('当前赛季已变化或无法写入，请刷新并重新识别截图')
    const heroes: InputHero[] = rows.value.flatMap((hero, index) =>
      hero.name.trim()
        ? [
            {
              position: index + 1,
              name: hero.name.trim(),
              level: hero.level,
              skills: hero.skills.flatMap((skill, slot) =>
                skill.name.trim()
                  ? [
                      {
                        slot: slot + 1,
                        name: skill.name.trim(),
                        level: skill.level,
                      },
                    ]
                  : [],
              ),
            },
          ]
        : [],
    )
    await send<Schema['TeamObservationView']>('/team-observations', {
      season_id: draftSeason,
      submission_id: submissionId,
      image_sha256: screenshot.value.image_sha256,
      ocr_version: screenshot.value.ocr_version,
      player_name: player.value.trim() || null,
      team_name: team.value.trim() || null,
      heroes,
      confirm: true,
    })
    setScreenshot(null)
    inputVersion.value++
    page.value = 1
    action.message.value = '队伍已保存'
    await reload()
  })
}

function changePage(next: number) {
  page.value = next
  void reload()
}
</script>

<template>
  <section>
    <h2>截图识别队伍</h2>
    <p>打开游戏中可查看的队伍详情。每次保存一支队伍的所见配置，未看见的字段可留空。</p>
    <ScreenshotInput
      :key="inputVersion"
      :disabled="action.busy.value"
      @screenshot="setScreenshot"
      @line="applyLine"
    />
    <form v-if="screenshot" @input="confirmed = false" @submit.prevent="save">
      <div class="filters">
        <label
          >将识别文字填入
          <select v-model="target">
            <option value="player">玩家昵称</option>
            <option value="team">队伍名称</option>
            <template v-for="(position, index) in positions" :key="position">
              <option :value="String(index)">{{ position }}武将</option>
              <option v-for="slot in 3" :key="slot" :value="`${index}-${slot - 1}`">
                {{ position }}战法 {{ slot }}
              </option>
            </template>
          </select>
        </label>
        <label>玩家昵称<input v-model="player" maxlength="128" @focus="target = 'player'" /></label>
        <label>队伍名称<input v-model="team" maxlength="128" @focus="target = 'team'" /></label>
      </div>
      <fieldset v-for="(hero, index) in rows" :key="index">
        <legend>{{ positions[index] }}</legend>
        <div class="filters">
          <label
            >武将名称<input v-model="hero.name" maxlength="128" @focus="target = String(index)"
          /></label>
          <label
            >武将等级<input
              :value="hero.level"
              type="number"
              min="0"
              max="65535"
              step="1"
              @input="hero.level = readLevel($event)"
          /></label>
        </div>
        <div v-for="(skill, slot) in hero.skills" :key="slot" class="filters">
          <label
            >战法 {{ slot + 1
            }}<input v-model="skill.name" maxlength="128" @focus="target = `${index}-${slot}`"
          /></label>
          <label
            >战法等级<input
              :value="skill.level"
              type="number"
              min="0"
              max="65535"
              step="1"
              @input="skill.level = readLevel($event)"
          /></label>
        </div>
      </fieldset>
      <p v-if="draftInvalid" class="notice">请补全对应的武将或战法名称，或清空该项。</p>
      <div class="actions">
        <label
          ><input v-model="confirmed" type="checkbox" @input.stop /> 已核对截图与队伍配置</label
        >
        <button
          :disabled="
            !confirmed ||
            !hasHero ||
            draftInvalid ||
            action.busy.value ||
            data?.season?.status !== 'active'
          "
        >
          保存队伍
        </button>
      </div>
    </form>
    <p v-if="action.error.value" class="error" role="alert">{{ action.error.value }}</p>
    <p v-if="action.message.value" class="success" role="status">{{ action.message.value }}</p>
  </section>
  <section>
    <div class="actions">
      <h2>当前赛季的队伍记录</h2>
      <button @click="reload">刷新</button>
    </div>
    <RequestState :loading="loading" :error="error" :empty="!!data && !data.total" />
    <template v-if="data?.items.length">
      <article v-for="item in data.items" :key="item.id">
        <h3>{{ item.player_name ?? '玩家未知' }} · {{ item.team_name ?? '队伍名称未知' }}</h3>
        <p>截图录入 {{ time(item.observed_at) }}</p>
        <ul>
          <li v-for="hero in item.heroes" :key="hero.position">
            {{ positions[hero.position - 1] }} · {{ hero.name }} · 等级 {{ hero.level ?? '未知' }}
            <ul v-if="hero.skills?.length">
              <li v-for="skill in hero.skills" :key="skill.slot">
                槽位 {{ skill.slot }} · {{ skill.name }} · 等级 {{ skill.level ?? '未知' }}
              </li>
            </ul>
            <span v-else> · 战法未记录</span>
          </li>
        </ul>
      </article>
      <Pager
        :page="data.page"
        :page-size="data.page_size"
        :total="data.total"
        :loading="loading"
        @change="changePage"
      />
    </template>
  </section>
</template>
