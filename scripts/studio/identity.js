'use strict';

function hex(bytes) {
  return Array.from(new Uint8Array(bytes), b => b.toString(16).padStart(2, '0')).join('');
}

// Store a non-extractable signing key under Studio's exact origin.
// The second transaction handles two tabs enrolling concurrently.
async function browserIdentity() {
  const db = await new Promise((resolve, reject) => {
    const open = indexedDB.open('badge-studio', 1);
    open.onupgradeneeded = () => open.result.createObjectStore('keys');
    open.onsuccess = () => resolve(open.result);
    open.onerror = () => reject(open.error);
  });
  function load(candidate) {
    return new Promise((resolve, reject) => {
      const tx = db.transaction('keys', candidate ? 'readwrite' : 'readonly');
      const store = tx.objectStore('keys');
      const read = store.get('identity');
      read.onsuccess = () => {
        if (!read.result && candidate) store.add(candidate, 'identity');
      };
      tx.oncomplete = () => resolve(read.result || candidate);
      tx.onabort = () => reject(tx.error);
    });
  }
  try {
    const keys = await load() || await load(await crypto.subtle.generateKey(
      {name:'ECDSA', namedCurve:'P-256'}, false, ['sign','verify']));
    return {
      key: hex(await crypto.subtle.exportKey('raw', keys.publicKey)),
      async sign(nonce, token) {
        const message = new TextEncoder().encode('badge-studio/v1:' + nonce + ':' + token);
        return hex(await crypto.subtle.sign(
          {name:'ECDSA', hash:'SHA-256'}, keys.privateKey, message));
      }
    };
  } finally {
    db.close();
  }
}
