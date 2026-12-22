<script setup>
import { watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { toast } from 'vue3-toastify'
import auth from './stores/auth'
import api from './services/api'
import { useNavigation } from './router/navigation'

const router = useRouter()
const route = useRoute()

const { isLoggedIn, username, sessionVersion, externalSessionVersion } = auth
const { navigate, retry, failure, blocked } = useNavigation(router)

watch(externalSessionVersion, () => {
  let target
  if (!isLoggedIn.value && !route.meta.public) target = { name: 'Login' }
  if (isLoggedIn.value && route.name === 'Login') {
    const redirect = route.query.redirect
    const invite = typeof redirect === 'string' && redirect.startsWith('/') && !redirect.startsWith('//')
      ? router.resolve(redirect)
      : null
    target = invite?.name === 'InviteJoin'
      ? { name: 'InviteJoin', params: { token: invite.params.token } }
      : { name: 'Home' }
  } else if (isLoggedIn.value && !route.meta.public && route.name !== 'Home') {
    target = { name: 'Home' }
  }
  if (target) void navigate(target, { block: true })
})

let logoutOperation = 0
const handleLogout = async () => {
  const operation = ++logoutOperation
  const session = auth.captureSession()
  // Спочатку серверний логаут: інкрементуємо token_version, щоб JWT
  // перестав працювати навіть якщо його скопіювали (навіть після «Вийти»).
  try {
    await api.post('/logout', undefined, { allowEmpty: true })
  } catch (error) {
    if (error.status === 429) {
      if (operation === logoutOperation && session.isCurrent()) toast.error(error.message)
      return
    }
  }
  if (operation === logoutOperation && session.isCurrent()) {
    auth.clearSession()
    await navigate({ name: 'Login' }, { block: true })
  }
}
</script>

<template>
  <div id="app">
    <nav class="navbar">
      <div class="nav-left">
        <router-link v-if="isLoggedIn" to="/" class="nav-link">
          Поїздки
        </router-link>
      </div>

      <div class="nav-right">
        <router-link v-if="!isLoggedIn" to="/login" class="nav-link">Увійти</router-link>

        <template v-else>
          <router-link to="/profile" class="nav-link user-link">👤 {{ username }}</router-link>
          <button @click="handleLogout" class="logout-btn">Вийти</button>
        </template>
      </div>
    </nav>

    <main class="content">
      <div v-if="failure" role="alert">
        Не вдалося відкрити сторінку.
        <button type="button" @click="retry">Спробувати ще раз</button>
      </div>
      <router-view v-if="!blocked && (isLoggedIn || route.meta.public)" :key="sessionVersion" />
    </main>
  </div>
</template>

<style>
body {
  font-family: Arial, sans-serif;
  margin: 0;
  background-color: #f4f6f8;
}
.navbar {
  background-color: #2c3e50;
  padding: 15px 30px;
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.nav-left, .nav-right {
  display: flex;
  align-items: center;
  gap: 20px;
}
.nav-link {
  color: #ecf0f1;
  text-decoration: none;
  font-weight: bold;
}
.nav-link.router-link-active {
  color: #42b883;
}
.user-link {
  color: #bdc3c7;
  font-size: 14px;
}
.user-link.router-link-active {
  color: #42b883;
}
.logout-btn {
  background-color: #e74c3c;
  color: white;
  border: none;
  padding: 6px 12px;
  border-radius: 4px;
  cursor: pointer;
  font-weight: bold;
  font-size: 14px;
}
.logout-btn:hover {
  background-color: #c0392b;
}
.content {
  padding: 20px;
}
</style>