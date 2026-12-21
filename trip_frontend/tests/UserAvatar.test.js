import { enableAutoUnmount, mount } from '@vue/test-utils'
import { afterEach, expect, test } from 'vitest'
import UserAvatar from '@/components/UserAvatar.vue'

enableAutoUnmount(afterEach)

test('UserAvatar replaces the initial with a placeholder when the account is deleted', async () => {
  const wrapper = mount(UserAvatar, { props: { username: 'olena' } })

  expect(wrapper.text()).toBe('O')

  await wrapper.setProps({ username: 'deleted_42' })

  expect(wrapper.text()).toBe('?')
})