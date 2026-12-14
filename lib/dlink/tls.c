#include "dlink_internal.h"

#include <pthread.h>
#include <stdlib.h>
#include <string.h>

#define DLINK_TLS_MAX_MODULES 64

typedef struct {
  bool used;
  uint32_t gen;
  const void *init;
  size_t filesz;
  size_t memsz;
  size_t align;
} tls_slot_t;

typedef struct thread_tls thread_tls_t;
struct thread_tls {
  thread_tls_t *prev;
  thread_tls_t *next;
  void *blocks[DLINK_TLS_MAX_MODULES + 1];
  uint32_t gens[DLINK_TLS_MAX_MODULES + 1];
};

typedef struct {
  uint64_t module;
  uint64_t offset;
} tls_index_t;

static tls_slot_t s_slots[DLINK_TLS_MAX_MODULES + 1];
static thread_tls_t *s_threads;
static Mutex s_lock;
static pthread_key_t s_key;
static bool s_key_ready;
static bool s_provided;
static __thread thread_tls_t *t_tls;

static void tls_free_blocks(thread_tls_t *t, uint32_t id) {
  free(t->blocks[id]);
  t->blocks[id] = NULL;
}

static void tls_thread_exit(void *p) {
  thread_tls_t *t = p;
  mutexLock(&s_lock);
  if (t->prev != NULL) {
    t->prev->next = t->next;
  } else {
    s_threads = t->next;
  }
  if (t->next != NULL) {
    t->next->prev = t->prev;
  }
  mutexUnlock(&s_lock);
  for (uint32_t i = 1; i <= DLINK_TLS_MAX_MODULES; i++) {
    free(t->blocks[i]);
  }
  free(t);
  t_tls = NULL;
}

static void *tls_get_slow(uint64_t id, uint64_t offset) {
  void *result = NULL;
  mutexLock(&s_lock);

  tls_slot_t *slot = &s_slots[id];
  if (!slot->used) {
    goto out;
  }

  thread_tls_t *t = t_tls;
  if (t == NULL) {
    t = calloc(1, sizeof(*t));
    if (t == NULL) {
      goto out;
    }
    t->next = s_threads;
    if (s_threads != NULL) {
      s_threads->prev = t;
    }
    s_threads = t;
    t_tls = t;
    pthread_setspecific(s_key, t);
  }

  if (t->blocks[id] != NULL && t->gens[id] != slot->gen) {
    tls_free_blocks(t, (uint32_t)id);
  }
  if (t->blocks[id] == NULL) {
    size_t align = slot->align < 16 ? 16 : slot->align;
    size_t size = (slot->memsz + align - 1) & ~(align - 1);
    void *block = aligned_alloc(align, size == 0 ? align : size);
    if (block == NULL) {
      goto out;
    }
    memcpy(block, slot->init, slot->filesz);
    memset((uint8_t *)block + slot->filesz, 0, size - slot->filesz);
    t->blocks[id] = block;
    t->gens[id] = slot->gen;
  }
  result = (uint8_t *)t->blocks[id] + offset;

out:
  mutexUnlock(&s_lock);
  return result;
}

static void *dlink_tls_get_addr(tls_index_t *ti) {
  uint64_t id = ti->module;
  if (id == 0 || id > DLINK_TLS_MAX_MODULES) {
    return NULL;
  }
  thread_tls_t *t = t_tls;
  if (t != NULL && t->blocks[id] != NULL && t->gens[id] == s_slots[id].gen) {
    return (uint8_t *)t->blocks[id] + ti->offset;
  }
  return tls_get_slow(id, ti->offset);
}

Result dlink_tls_register(dlink_module_t *mod) {
  Result r = DLINK_OK;
  mutexLock(&s_lock);

  if (!s_key_ready) {
    if (pthread_key_create(&s_key, tls_thread_exit) != 0) {
      r = DLINK_ERR_OUT_OF_MEMORY;
      goto out;
    }
    s_key_ready = true;
  }

  uint32_t id = 0;
  for (uint32_t i = 1; i <= DLINK_TLS_MAX_MODULES; i++) {
    if (!s_slots[i].used) {
      id = i;
      break;
    }
  }
  if (id == 0) {
    r = DLINK_ERR_TLS_TOO_MANY_MODULES;
    goto out;
  }

  tls_slot_t *slot = &s_slots[id];
  slot->used = true;
  slot->gen++;
  slot->init = (const uint8_t *)mod->input.base + mod->input.tls_off;
  slot->filesz = mod->input.tls_filesz;
  slot->memsz = mod->input.tls_memsz;
  slot->align = mod->input.tls_align;
  mod->tls_id = id;

out:
  mutexUnlock(&s_lock);
  if (R_SUCCEEDED(r) && !s_provided) {
    r = dlink_provide("__tls_get_addr", (void *)dlink_tls_get_addr);
    s_provided = R_SUCCEEDED(r);
  }
  return r;
}

void dlink_tls_unregister(dlink_module_t *mod) {
  uint32_t id = mod->tls_id;
  mutexLock(&s_lock);
  for (thread_tls_t *t = s_threads; t != NULL; t = t->next) {
    tls_free_blocks(t, id);
  }
  s_slots[id].used = false;
  mutexUnlock(&s_lock);
  mod->tls_id = 0;
}
