export const isDeletedUsername = username => username?.toLowerCase().startsWith('deleted_') ?? false

export function deletedAccountLabel(id) {
  return id == null ? 'Видалений акаунт' : `Видалений акаунт №${id}`
}

export function displayUsername(username, fallback = deletedAccountLabel()) {
  return isDeletedUsername(username) ? deletedAccountLabel() : username || fallback
}

export function displayUser(user) {
  return isDeletedUsername(user?.username) ? deletedAccountLabel(user.id) : displayUsername(user?.username)
}