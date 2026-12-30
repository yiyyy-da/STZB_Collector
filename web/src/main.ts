import { createApp } from 'vue'
import { createRouter, createWebHashHistory } from 'vue-router'
import App from './App.vue'
import Overview from './pages/Overview.vue'
import Battles from './pages/Battles.vue'
import BattleDetail from './pages/BattleDetail.vue'
import Sieges from './pages/Sieges.vue'
import References from './pages/References.vue'
import Seasons from './pages/Seasons.vue'
import TeamObservations from './pages/TeamObservations.vue'
import PlayerTeams from './pages/PlayerTeams.vue'
import LineupStats from './pages/LineupStats.vue'
import './style.css'

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    { path: '/', component: Overview },
    { path: '/battles', component: Battles },
    { path: '/battles/:id', component: BattleDetail },
    { path: '/teams', component: TeamObservations },
    { path: '/player-teams', component: PlayerTeams },
    { path: '/lineup-stats', component: LineupStats },
    { path: '/sieges', component: Sieges },
    { path: '/references', component: References },
    { path: '/seasons', component: Seasons },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})
createApp(App).use(router).mount('#app')
