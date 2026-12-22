import { createRouter, createWebHistory } from 'vue-router'
import auth from '../stores/auth'

const routes = [
  {
    path: '/',
    name: 'Home',
    component: () => import('../views/HomeView.vue')
  },
  {
    path: '/login',
    name: 'Login',
    meta: { public: true },
    component: () => import('../views/LoginView.vue')
  },
  {
    path: '/profile',
    name: 'Profile',
    component: () => import('../views/ProfileView.vue')
  },
  {
    path: '/trips/:id',
    name: 'TripDetail',
    component: () => import('../views/TripDetailView.vue')
  },
  {
    path: '/invite/:token',
    name: 'InviteJoin',
    component: () => import('../views/InviteView.vue')
  }
]

const router = createRouter({
  history: createWebHistory(),
  routes
})

router.beforeEach((to) => {
  const isAuthenticated = auth.isLoggedIn.value

  if (!isAuthenticated && !to.meta.public) {
    return { name: 'Login', query: { redirect: to.fullPath } }
  }

  if (isAuthenticated && to.name === 'Login') {
    return { name: 'Home' }
  }
})

export default router