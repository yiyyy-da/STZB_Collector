import { expect, test, type Page } from '@playwright/test'
import type { Schema, Status } from '../src/api'

// 明确标识的合成 API 夹具只验证前端交互，不作为真实协议或统计验收。
const now = '2026-11-18T01:00:00Z'
const season: Schema['SeasonView'] = {
  id: '9007199254740993',
  display_name: '合成测试赛季',
  server_key: null,
  season_key: null,
  status: 'active',
  seq: 1,
  is_current: true,
  started_at: null,
  closed_at: null,
  cleanup_completed_at: null,
  created_at: now,
  updated_at: now,
  context_json: {},
  cleanup: null,
}
const status: Status = {
  service: { status: 'ready', version: 'test', server_time: now, phase: 'backend_api' },
  season,
  season_status: 'available',
  capture: {
    status: 'stopped',
    dropped_packet_count: null,
    last_message_at: null,
    packet_count: 0,
    gap_count: 0,
    pipeline_status: 'packet_count_only',
  },
  parser: {
    parsed_message_count: 0,
    partial_message_count: 0,
    error_message_count: 0,
    unknown_message_count: 0,
  },
  dependencies: {},
}
const battle: Schema['BattleSummary'] = {
  id: '9007199254740995',
  season_id: season.id,
  season_seq: 1,
  identity_scope_key: 'synthetic-session',
  battle_key: '003104194',
  identity_status: 'unknown',
  configuration_status: 'configuration_only',
  event_time_utc: null,
  first_seen_at: now,
  last_seen_at: now,
  created_at: now,
  updated_at: now,
  attack_summary: {
    player_name: '合成攻方',
    hero_count: 1,
    is_npc: false,
    heroes: [
      {
        id: '9007199254740997',
        hero_ref: '00100794',
        hero_name: '合成武将',
        hero_level: 0,
        position_no: 1,
        position_status: 'unknown',
        skills: [],
      },
    ],
  },
  defend_summary: { player_name: null, hero_count: null, is_npc: true },
}
function pageOf<T>(items: T[], total = items.length) {
  return { items, total, page: 1, page_size: 20, updated_at: now, season }
}
async function mockStatus(page: Page, value = status) {
  await page.route('**/api/status', (route) => route.fulfill({ json: value }))
}

test('实际无数据库服务显示依赖错误和未知丢包', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByText('未配置', { exact: true })).toBeVisible()
  await expect(page.getByText('未知 / 0', { exact: true })).toBeVisible()
  await page.getByRole('link', { name: '队伍组成', exact: true }).click()
  await expect(page.getByRole('alert')).toContainText('database_unavailable')
  await expect(page.getByRole('alert')).toContainText('请求 ID')
})

test('合成界面：筛选分页、导出和字符串 ID 详情', async ({ page }) => {
  await mockStatus(page)
  const queries: URL[] = []
  await page.route('**/api/battles?*', async (route) => {
    const url = new URL(route.request().url())
    queries.push(url)
    await route.fulfill({
      json: { ...pageOf([battle], 21), page: Number(url.searchParams.get('page') ?? 1) },
    })
  })
  await page.route(`**/api/battles/${battle.id}`, (route) =>
    route.fulfill({
      json: {
        ...battle,
        season,
        sides: [
          {
            id: '1',
            battle_id: battle.id,
            side_code: 'attack',
            player_ref: null,
            player_name: null,
            is_npc: true,
            alliance_ref: null,
            alliance_name: null,
            heroes: [
              {
                id: '2',
                battle_side_id: '1',
                hero_ref: '00100794',
                hero_name: null,
                hero_level: 0,
                position_no: 1,
                original_index: 0,
                position_status: 'unknown',
                skills: [
                  {
                    id: '3',
                    battle_hero_id: '2',
                    slot_no: 1,
                    skill_ref: null,
                    skill_name: null,
                    skill_level: null,
                    slot_status: 'unknown',
                  },
                ],
                stats: [
                  {
                    id: '4',
                    battle_hero_id: '2',
                    stat_key: 'test-stat',
                    skill_slot_no: null,
                    skill_ref: '00200269',
                    activation_count: 0,
                    damage_amount: null,
                    rescue_amount: 0,
                    stat_status: 'partial',
                  },
                ],
              },
            ],
          },
        ],
        sources: [],
      } satisfies Schema['BattleDetail'],
    }),
  )
  let exportQuery = ''
  await page.route('**/api/exports/battles?*', async (route) => {
    exportQuery = route.request().url()
    await route.fulfill({
      body: 'synthetic download fixture',
      contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    })
  })
  await page.goto('/#/battles')
  await expect(page.getByRole('link', { name: battle.battle_key, exact: true })).toBeVisible()
  await page.getByText('筛选队伍记录', { exact: true }).click()
  await page.getByLabel('游戏战报编号').fill(battle.battle_key)
  await page.getByRole('button', { name: '查询', exact: true }).click()
  await expect.poll(() => queries.at(-1)?.searchParams.get('battle_key')).toBe(battle.battle_key)
  await page.getByRole('button', { name: '下一页' }).click()
  await expect.poll(() => queries.at(-1)?.searchParams.get('page')).toBe('2')
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出当前查询 Excel' }).click()
  expect((await download).suggestedFilename()).toBe('stzb-battles.xlsx')
  expect(new URL(exportQuery).searchParams.get('battle_key')).toBe(battle.battle_key)
  expect(new URL(exportQuery).searchParams.has('page')).toBe(false)
  await page.getByRole('link', { name: battle.battle_key, exact: true }).click()
  await expect(page).toHaveURL(new RegExp(battle.id))
  await expect(page.getByText('ID 00100794', { exact: true })).toBeVisible()
  await expect(page.getByText('等级 0', { exact: true })).toBeVisible()
  await expect(page.getByText('展示位置未知', { exact: false })).toBeVisible()
  await page.getByText('查看已解析战斗统计', { exact: true }).click()
  const cells = page.getByRole('row').filter({ hasText: 'test-stat / 00200269' }).getByRole('cell')
  await expect(cells.nth(2)).toHaveText('0')
  await expect(cells.nth(3)).toHaveText('未知')
})

test('队伍卡片直接显示配置、未知和真实零，窄屏不溢出', async ({ page }) => {
  await mockStatus(page)
  const fixture = structuredClone(battle)
  fixture.configuration_status = 'conflict'
  const hero = fixture.attack_summary.heroes![0]!
  hero.screenshot_configuration = {
    position: 'vanguard',
    treasure_name: '合成宝物',
    troop_type: '合成兵种',
    skill_2: '不得显示的空槽战法',
    skill_3: '截图核对战法',
    sources: [],
  }
  hero.skills = [
    {
      id: '1',
      battle_hero_id: hero.id,
      slot_no: 1,
      skill_ref: '00200269',
      skill_name: null,
      skill_level: 0,
      slot_status: 'configured',
    },
    {
      id: '2',
      battle_hero_id: hero.id,
      slot_no: 2,
      skill_ref: null,
      skill_name: null,
      skill_level: null,
      slot_status: 'confirmed_empty',
    },
  ]
  fixture.defend_summary.heroes = [
    {
      id: '9007199254740999',
      hero_ref: '00123456',
      hero_name: null,
      hero_level: null,
      position_no: 1,
      position_status: 'unknown',
      skills: [
        {
          id: '3',
          battle_hero_id: '9007199254740999',
          slot_no: 1,
          skill_ref: null,
          skill_name: null,
          skill_level: null,
          slot_status: 'unknown',
        },
      ],
    },
  ]
  let detailRequests = 0
  await page.route('**/api/battles?*', (route) => route.fulfill({ json: pageOf([fixture]) }))
  await page.route(`**/api/battles/${battle.id}`, (route) => {
    detailRequests++
    return route.abort()
  })
  await page.goto('/#/battles')
  await expect(page.getByRole('heading', { name: '队伍组成' })).toBeVisible()
  await expect(page.getByRole('heading', { name: '合成攻方' })).toBeVisible()
  const attack = page.locator('.team-configuration').first()
  await expect(attack).toContainText('合成武将')
  await expect(attack).toContainText('等级 0')
  await expect(attack).toContainText('前锋')
  await expect(attack).toContainText('合成宝物')
  await expect(attack).toContainText('合成兵种')
  await expect(attack).toContainText('ID 00200269')
  await expect(attack).toContainText('0级')
  await expect(attack).toContainText('已确认空槽')
  await expect(attack).toContainText('截图核对战法')
  await expect(attack).not.toContainText('不得显示的空槽战法')
  const defense = page.locator('.team-configuration').last()
  await expect(defense).toContainText('用户名称未采集')
  await expect(defense).toContainText('ID 00123456')
  await expect(defense).toContainText('等级 未知')
  await expect(defense).toContainText('展示位置未知')
  await expect(defense).toContainText('未知 · 槽位未核实')
  await expect(defense.getByText('未采集', { exact: true })).toHaveCount(2)
  await expect(page.getByText('配置存在冲突，请核对来源')).toBeVisible()
  await expect(page.getByLabel('游戏战报编号')).toBeHidden()
  expect(detailRequests).toBe(0)
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(attack).toBeVisible()
  await expect
    .poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
    .toBe(true)
  await page.screenshot({ path: '../.local/team-composition-mobile.png', fullPage: true })
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.screenshot({ path: '../.local/team-composition-desktop.png', fullPage: true })
})

test('战报补录选择正确阵营和武将后才提交', async ({ page }) => {
  await mockStatus(page)
  const hero = {
    id: '9007199254740997',
    battle_side_id: '2',
    position_no: 1,
    original_index: 0,
    hero_ref: '00123456',
    hero_name: null,
    hero_level: 36,
    position_status: 'unknown' as const,
    skills: [],
    stats: [],
  }
  const fixture = {
    id: '2',
    battle_id: battle.id,
    side_code: 'defend' as const,
    player_name: null,
    player_ref: null,
    alliance_name: null,
    alliance_ref: null,
    heroes: [hero],
  }
  const hash = 'ab'.repeat(32)
  const screenshot = { image_sha256: hash, ocr_version: 'windows-ocr-zh-hans-1' }
  let saved: unknown
  await page.route(`**/api/battles/${battle.id}`, (route) =>
    route.fulfill({ json: { ...battle, sides: [fixture], sources: [] } }),
  )
  await page.route('**/api/screenshots/preview', (route) =>
    route.fulfill({ json: { ...screenshot, lines: ['核对昵称', '核对宝物', '核对兵种'] } }),
  )
  await page.route(`**/api/battles/${battle.id}/screenshot-configuration`, (route) => {
    saved = route.request().postDataJSON()
    return route.fulfill({ json: { ...battle, sides: [fixture], sources: [] } })
  })
  await page.goto(`/#/battles/${battle.id}?side=defend`)
  await expect(page.getByRole('heading', { name: '用户名称未采集' }).last()).toBeVisible()
  await expect(page.getByText('宝物', { exact: true }).last()).toBeVisible()
  await page.getByRole('button', { name: '从截图补录昵称与配置' }).click()
  await page.locator('input[type=file]').setInputFiles({
    name: 'synthetic.png',
    mimeType: 'image/png',
    buffer: Buffer.from(
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl6edcAAAAASUVORK5CYII=',
      'base64',
    ),
  })
  await expect(page.getByLabel('要补录的阵营')).toHaveValue('defend')
  await page.getByRole('button', { name: '核对昵称', exact: true }).click()
  await page.getByLabel('宝物', { exact: true }).focus()
  await page.getByRole('button', { name: '核对宝物', exact: true }).click()
  await page.getByLabel('兵种', { exact: true }).focus()
  await page.getByRole('button', { name: '核对兵种', exact: true }).click()
  await page.getByLabel('站位', { exact: true }).selectOption('center')
  await expect(page.getByRole('button', { name: '保存战报配置' })).toBeDisabled()
  await page.getByLabel(/已核对战报/).check()
  await page.getByRole('button', { name: '保存战报配置' }).click()
  await expect(page.getByText('战报配置已保存')).toBeVisible()
  expect(saved).toEqual({
    ...screenshot,
    side_code: 'defend',
    player_name: '核对昵称',
    confirm: true,
    heroes: [
      { hero_id: hero.id, treasure_name: '核对宝物', troop_type: '核对兵种', position: 'center' },
    ],
  })
})

test('合成界面：采集 starting 与 running 分开、离线路径原样传递', async ({ page }) => {
  const current = structuredClone(status)
  await mockStatus(page, current)
  let body: Schema['CaptureStart'] | undefined
  await page.route('**/api/capture/start', async (route) => {
    body = route.request().postDataJSON() as Schema['CaptureStart']
    current.capture.status = 'starting'
    current.capture.session_id = '9007199254740997'
    await route.fulfill({
      json: { session_id: current.capture.session_id, status: 'starting', started_at: now },
    })
  })
  await page.route('**/api/status', (route) => route.fulfill({ json: current }))
  await page.goto('/')
  await page.getByLabel('输入方式').selectOption('offline')
  await page.getByLabel('受控数据目录中的相对文件路径').fill('synthetic.pcapng')
  await page.getByRole('button', { name: '启动', exact: true }).click()
  await expect(page.getByText('已接受启动', { exact: false })).toBeVisible()
  await expect(page.locator('.summary')).toContainText('启动中')
  expect(body?.season_id).toBe(season.id)
  expect(body?.input_ref).toBe('synthetic.pcapng')
  expect(body?.interface_name).toBeUndefined()
})

test('合成界面：选择 MuMu 候选连接生成采集过滤，离线时不发送 BPF', async ({ page }) => {
  await mockStatus(page)
  const filter =
    'tcp and ((dst host 198.51.100.10 and dst port 10000) or (src host 198.51.100.10 and src port 10000))'
  await page.route('**/api/capture/interfaces', (route) =>
    route.fulfill({
      json: {
        items: [
          {
            name: 'synthetic-interface',
            display_name: '合成网卡',
            address: null,
            is_up: null,
            capture_available: null,
            error: null,
          },
        ],
        explanation: '合成界面测试，不打开网卡',
      },
    }),
  )
  await page.route('**/api/capture/mumu-connections', (route) =>
    route.fulfill({
      json: {
        processes: [{ process_id: '123', process_name: 'MuMuNxMain.exe' }],
        items: [
          {
            process_id: '123',
            process_name: 'MuMuNxMain.exe',
            local_address: '192.0.2.1',
            local_port: 50000,
            remote_address: '198.51.100.10',
            remote_port: 10000,
            capture_filter: filter,
            game_identity_status: 'unverified',
          },
        ],
        sampled_at: now,
        truncated: false,
        explanation: '候选连接，不能单凭进程名证明游戏来源',
      },
    }),
  )
  const bodies: Schema['CaptureStart'][] = []
  await page.route('**/api/capture/start', (route) => {
    bodies.push(route.request().postDataJSON() as Schema['CaptureStart'])
    return route.fulfill({ json: { session_id: '123', status: 'starting', started_at: now } })
  })
  await page.goto('/')
  await expect(page.getByRole('button', { name: '启动', exact: true })).toBeDisabled()
  await page.getByRole('button', { name: '列举网卡' }).click()
  await page.getByRole('combobox', { name: /^网卡/ }).selectOption('synthetic-interface')
  await page.getByRole('button', { name: '查找 MuMu 连接' }).click()
  await page.getByLabel('MuMu 候选服务端（游戏来源待核对）').selectOption(filter)
  await expect(page.getByLabel('采集过滤（BPF）')).toHaveValue(filter)
  await page.getByRole('button', { name: '启动', exact: true }).click()
  await expect.poll(() => bodies.length).toBe(1)
  expect(bodies[0]?.connection_filter).toEqual({ capture_filter: filter })
  await page.getByLabel('输入方式').selectOption('offline')
  await page.getByLabel('受控数据目录中的相对文件路径').fill('synthetic.pcapng')
  await page.getByRole('button', { name: '启动', exact: true }).click()
  await expect.poll(() => bodies.length).toBe(2)
  expect(bodies[1]?.connection_filter).toEqual({})
})

test('合成界面：清理必须预览、输入字符串 ID 后才可提交', async ({ page }) => {
  await mockStatus(page)
  let closes = 0
  await page.route('**/api/seasons', (route) => route.fulfill({ json: { items: [season] } }))
  await page.route(`**/api/seasons/${season.id}/cleanup-preview`, (route) =>
    route.fulfill({
      json: {
        season_id: season.id,
        status: 'active',
        estimated_counts: { battles: 17, artifacts: 2 },
      },
    }),
  )
  await page.route(`**/api/seasons/${season.id}/close`, async (route) => {
    closes++
    expect(route.request().postDataJSON()).toEqual({
      confirm: true,
      delete_raw_messages: true,
      delete_managed_artifacts: true,
    })
    await route.fulfill({
      json: {
        season_id: season.id,
        status: 'closing',
        cleanup_task_id: 'synthetic-cleanup',
        estimated_counts: {},
      },
    })
  })
  await page.goto('/#/seasons')
  await page.getByRole('button', { name: '预览清理', exact: true }).click()
  await expect(page.getByRole('cell', { name: '17', exact: true })).toBeVisible()
  const confirm = page.getByRole('button', { name: '确认结束并删除' })
  await expect(confirm).toBeDisabled()
  expect(closes).toBe(0)
  await page.getByLabel(`输入赛季内部 ID「${season.id}」确认`).fill(season.id)
  await confirm.click()
  await expect.poll(() => closes).toBe(1)
  await expect(page.getByRole('status')).toContainText('已受理')
})

test('合成界面：资料新增与编辑保持原始 ID', async ({ page }) => {
  await mockStatus(page)
  const items: Schema['ReferenceView'][] = []
  await page.route('**/api/references**', async (route) => {
    const request = route.request()
    if (request.method() === 'POST') {
      const body = request.postDataJSON() as Schema['ReferenceCreate']
      items.push({
        ...body,
        id: '9007199254740999',
        status: body.status ?? 'unverified',
        source_version: body.source_version ?? 'unknown',
        metadata: null,
        created_at: now,
        updated_at: now,
      })
      await route.fulfill({ status: 201, json: items[0] })
    } else if (request.method() === 'PATCH') {
      const patch = request.postDataJSON() as Schema['ReferenceUpdate']
      Object.assign(items[0], patch)
      await route.fulfill({ json: items[0] })
    } else await route.fulfill({ json: pageOf(items) })
  })
  await page.goto('/#/references')
  const form = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: '新增资料' }) })
  await form.getByLabel('原始 ID').fill('00123')
  await form.getByLabel('名称', { exact: true }).fill('合成测试武将')
  await form.getByLabel('来源', { exact: true }).fill('合成测试')
  await page.getByRole('button', { name: '保存资料' }).click()
  await expect(page.getByRole('cell', { name: '00123', exact: true })).toBeVisible()
  await page.getByRole('button', { name: '编辑', exact: true }).click()
  await expect(page.getByLabel('原始 ID').last()).toBeDisabled()
  await page.getByLabel('名称', { exact: true }).fill('已修改的合成武将')
  await page.getByRole('button', { name: '保存资料' }).click()
  await expect(page.getByRole('cell', { name: '已修改的合成武将' })).toBeVisible()
  expect(items[0]?.external_id).toBe('00123')
})

test('合成界面：玩家队伍按玩家或同盟查询、导出', async ({ page }) => {
  await mockStatus(page)
  const items: Schema['PlayerTeamItem'][] = [
    {
      source: 'battle',
      observed_at: now,
      player_name: '合成玩家',
      alliance_name: '合成同盟',
      team_name: null,
      side_code: 'attack',
      battle_id: battle.id,
      battle_key: battle.battle_key,
      heroes: [
        {
          position_no: 1,
          position_status: 'confirmed',
          hero_ref: '00100794',
          hero_name: '合成武将',
          hero_level: null,
          skills: [
            {
              slot_no: 1,
              skill_ref: '00200269',
              skill_name: '合成战法',
              skill_level: 0,
              slot_status: 'configured',
            },
          ],
        },
        {
          position_no: 2,
          position_status: 'unknown',
          hero_ref: '00888888',
          hero_name: null,
          hero_level: null,
          skills: [],
        },
      ],
    },
    {
      source: 'team_observation',
      observed_at: now,
      player_name: '合成玩家',
      team_name: '合成队伍',
      side_code: null,
      battle_id: null,
      battle_key: null,
      heroes: [
        {
          position_no: 2,
          position_status: null,
          hero_ref: null,
          hero_name: '截图武将',
          hero_level: null,
          skills: [
            {
              slot_no: 2,
              skill_ref: null,
              skill_name: '截图战法',
              skill_level: 0,
              slot_status: 'configured',
            },
          ],
        },
      ],
    },
  ]
  const queries: URL[] = []
  await page.route('**/api/player-teams?*', async (route) => {
    const url = new URL(route.request().url())
    queries.push(url)
    await route.fulfill({
      json: { ...pageOf(items, 21), page: Number(url.searchParams.get('page') ?? 1) },
    })
  })
  await page.route('**/api/player-teams/alliances', async (route) =>
    route.fulfill({
      json: {
        items: [{ alliance_name: '合成同盟', team_count: 21, player_count: 5 }],
        updated_at: now,
        season,
      } satisfies Schema['PlayerTeamAlliances'],
    }),
  )
  let exportQuery = ''
  await page.route('**/api/exports/player_teams?*', async (route) => {
    exportQuery = route.request().url()
    await route.fulfill({
      body: 'synthetic download fixture',
      contentType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    })
  })
  await page.goto('/#/player-teams')
  await expect(page.getByRole('button', { name: '查询', exact: true })).toBeDisabled()
  await expect(
    page.getByRole('option', { name: '合成同盟（5 名玩家 / 21 支队伍）' }),
  ).toBeAttached()
  await page.getByLabel('玩家名称').fill('合成玩家')
  await page.getByRole('button', { name: '查询', exact: true }).click()
  await expect.poll(() => queries.at(-1)?.searchParams.get('player_name')).toBe('合成玩家')
  await expect(page.getByRole('heading', { name: '查询结果' })).toBeVisible()
  await expect(page.getByText('共 21 支队伍', { exact: false })).toBeVisible()
  await expect(page.getByText('战报采集', { exact: true })).toBeVisible()
  await expect(page.getByText('攻方', { exact: true })).toBeVisible()
  await expect(page.getByText('合成同盟', { exact: true })).toBeVisible()
  await expect(page.getByText('ID 00888888', { exact: true })).toBeVisible()
  await expect(page.getByText('截图武将', { exact: true })).toBeVisible()
  await expect(page.getByText('合成队伍', { exact: true })).toBeVisible()
  await expect(page.getByText('0级', { exact: false })).toHaveCount(2)
  await expect(page.getByText('战法未记录', { exact: false })).toHaveCount(1)
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: '导出当前结果 Excel' }).click()
  expect((await download).suggestedFilename()).toBe('stzb-player_teams.xlsx')
  expect(new URL(exportQuery).searchParams.get('player_name')).toBe('合成玩家')
  expect(new URL(exportQuery).searchParams.has('page')).toBe(false)
  await page.getByRole('button', { name: '下一页' }).click()
  await expect.poll(() => queries.at(-1)?.searchParams.get('page')).toBe('2')
  await page.getByLabel('同盟').selectOption('合成同盟')
  await page.getByRole('button', { name: '查询', exact: true }).click()
  await expect.poll(() => queries.at(-1)?.searchParams.get('alliance_name')).toBe('合成同盟')
  await page.getByRole('link', { name: `来源战报 ${battle.battle_key}` }).click()
  await expect(page).toHaveURL(new RegExp(`/battles/${battle.id}`))
})

test('合成界面：阵容胜率统计跨玩家聚合、版本明细与筛选', async ({ page }) => {
  await mockStatus(page)
  const lineup: Schema['LineupTeamItem'] = {
    signature: 'a'.repeat(16),
    heroes: [
      {
        position_no: 1,
        position_status: null,
        hero_ref: '00100794',
        hero_name: '合成武将',
        hero_level: null,
        skills: [],
      },
      {
        position_no: 2,
        position_status: null,
        hero_ref: '00888888',
        hero_name: null,
        hero_level: null,
        skills: [],
      },
    ],
    battle_stats: { battles: 30, wins: 21, losses: 6, draws: 3, win_rate: 0.7, draw_rate: 0.1 },
    player_count: 4,
    season_count: 2,
    last_seen_at: now,
    versions: [
      {
        signature: 'b'.repeat(16),
        heroes: [
          {
            position_no: 1,
            position_status: null,
            hero_ref: '00100794',
            hero_name: '合成武将',
            hero_level: null,
            skills: [
              {
                slot_no: 1,
                skill_ref: '00200269',
                skill_name: '合成战法',
                skill_level: null,
                slot_status: 'configured',
              },
            ],
          },
          {
            position_no: 2,
            position_status: null,
            hero_ref: '00888888',
            hero_name: null,
            hero_level: null,
            skills: [],
          },
        ],
        battle_stats: {
          battles: 20,
          wins: 15,
          losses: 4,
          draws: 1,
          win_rate: 0.75,
          draw_rate: 0.05,
        },
        player_count: 3,
        season_count: 2,
        last_seen_at: now,
      },
      {
        signature: 'c'.repeat(16),
        heroes: [
          {
            position_no: 1,
            position_status: null,
            hero_ref: '00100794',
            hero_name: '合成武将',
            hero_level: null,
            skills: [
              {
                slot_no: 1,
                skill_ref: '00333333',
                skill_name: '合成战法二',
                skill_level: null,
                slot_status: 'configured',
              },
            ],
          },
          {
            position_no: 2,
            position_status: null,
            hero_ref: '00888888',
            hero_name: null,
            hero_level: null,
            skills: [],
          },
        ],
        battle_stats: { battles: 10, wins: 6, losses: 2, draws: 2, win_rate: 0.6, draw_rate: 0.2 },
        player_count: 1,
        season_count: 1,
        last_seen_at: now,
      },
    ],
  }
  const queries: URL[] = []
  await page.route('**/api/lineup-stats?*', async (route) => {
    const url = new URL(route.request().url())
    queries.push(url)
    await route.fulfill({
      json: { ...pageOf([lineup], 21), page: Number(url.searchParams.get('page') ?? 1) },
    })
  })
  await page.goto('/')
  await page.getByRole('link', { name: '阵容胜率', exact: true }).click()
  await expect(page.getByRole('heading', { name: '统计结果' })).toBeVisible()
  await expect(page.getByText('共 21 支队伍组合', { exact: false })).toBeVisible()
  await expect(page.getByText('参战 30 场', { exact: false })).toBeVisible()
  await expect(page.getByText('4 名玩家使用过', { exact: true })).toBeVisible()
  await expect(page.getByText('跨 2 个赛季', { exact: true })).toBeVisible()
  await expect(page.getByText('70.0%', { exact: true })).toBeVisible()
  await expect(page.getByText('ID 00888888', { exact: true }).first()).toBeVisible()
  await expect(page.getByText('大营', { exact: true }).first()).toBeVisible()
  await page.getByLabel('武将名称').fill('合成武将')
  await page.getByRole('button', { name: '查询', exact: true }).click()
  await expect.poll(() => queries.at(-1)?.searchParams.get('hero_name')).toBe('合成武将')
  await expect.poll(() => queries.at(-1)?.searchParams.get('min_battles')).toBe('1')
  await page.getByLabel('排序').selectOption('draw_rate')
  await page.getByRole('button', { name: '查询', exact: true }).click()
  await expect.poll(() => queries.at(-1)?.searchParams.get('sort_by')).toBe('draw_rate')
  await page.getByRole('button', { name: '版本明细（2 个战法版本）' }).click()
  await expect(page.getByText('参战 20 场', { exact: false })).toBeVisible()
  await expect(page.getByText('参战 10 场', { exact: false })).toBeVisible()
  await expect(page.getByText('75.0%', { exact: true })).toBeVisible()
  await expect(page.getByText('合成战法二', { exact: false })).toBeVisible()
  await expect(page.getByText('3 名玩家 / 跨 2 个赛季', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: '收起版本明细' }).click()
  await expect(page.getByText('合成战法二', { exact: false })).toBeHidden()
  await page.getByRole('button', { name: '下一页' }).click()
  await expect.poll(() => queries.at(-1)?.searchParams.get('page')).toBe('2')
})

test('实际 SSE 配合合成列表：通知和断线重连均触发 REST 补查', async ({ page }) => {
  await mockStatus(page)
  let queries = 0
  await page.route('**/api/battles?*', (route) => {
    queries++
    return route.fulfill({ json: pageOf([]) })
  })
  await page.goto('/#/battles')
  await expect(page.locator('.summary')).toContainText('已连接')
  await expect.poll(() => queries).toBeGreaterThanOrEqual(2)
  const beforeEvent = queries
  expect((await page.request.post('/test/notify')).ok()).toBe(true)
  await expect.poll(() => queries).toBeGreaterThan(beforeEvent)
  const beforeDisconnect = queries
  expect((await page.request.post('/test/disconnect')).ok()).toBe(true)
  await expect(page.locator('.summary')).toContainText('正在重连')
  await expect.poll(() => queries).toBeGreaterThan(beforeDisconnect)
  const beforeReconnect = queries
  await expect(page.locator('.summary')).toContainText('已连接')
  await expect.poll(() => queries).toBeGreaterThan(beforeReconnect)
})
