// Shared by the settings form and the extension's isolated world on the same
// loopback origin. Only a non-extractable CryptoKey lives in IndexedDB.
(root => {
  async function keyStore(id, operation, value) {
    const db = await new Promise((resolve, reject) => {
      const opening = indexedDB.open('keji-teaching-keys', 1)
      opening.onupgradeneeded = () => opening.result.createObjectStore('keys')
      opening.onsuccess = () => resolve(opening.result)
      opening.onerror = () => reject(opening.error)
    })
    try {
      return await new Promise((resolve, reject) => {
        const tx = db.transaction('keys', operation === 'get' ? 'readonly' : 'readwrite')
        const keys = tx.objectStore('keys')
        const request = operation === 'add' ? keys.add(value, id) : keys[operation](id)
        tx.oncomplete = () => resolve(request.result)
        tx.onabort = () => reject(tx.error)
      })
    } finally { db.close() }
  }

  function parameters(userId, keyId, iv) {
    const additionalData = new TextEncoder().encode('keji-teaching-v1:' + userId + ':' + keyId)
    return {name:'AES-GCM', iv, additionalData}
  }

  async function seal(userId, student, password) {
    const keyId = crypto.randomUUID().replaceAll('-', '')
    const key = await crypto.subtle.generateKey({name:'AES-GCM', length:256}, false, ['encrypt','decrypt'])
    const iv = crypto.getRandomValues(new Uint8Array(12))
    const data = new TextEncoder().encode(JSON.stringify({student, password}))
    const ciphertext = await crypto.subtle.encrypt(parameters(userId, keyId, iv), key, data)
    const sealed = btoa(String.fromCharCode(...iv, ...new Uint8Array(ciphertext)))
    await keyStore(keyId, 'add', key)
    return {keyId, sealed}
  }

  root.KejiVault = {
    seal, parameters,
    get: id => keyStore(id, 'get'),
    remove: id => keyStore(id, 'delete'),
  }
})(globalThis)
