type CacheEntry = { value: unknown; expires: number };
type CacheState = {
  entries: Map<string, CacheEntry>;
  pending: Map<string, Promise<unknown>>;
  generation: number;
  sectionGenerations: Map<string, number>;
};

const globalCache = globalThis as typeof globalThis & { starApiResponseCache?: CacheState };
const responseCache = globalCache.starApiResponseCache ??= {
  entries: new Map(),
  pending: new Map(),
  generation: 0,
  sectionGenerations: new Map(),
};
responseCache.sectionGenerations ??= new Map();

const cacheTtl = 60 * 60 * 1000;

function sectionFromKey(key: string) {
  const query = key.slice(key.indexOf(":") + 1);
  return new URLSearchParams(query).get("section") ?? "directory";
}

export async function cachedStarResponse<T>(key: string, section: string, load: () => Promise<T>): Promise<T> {
  const entry = responseCache.entries.get(key);
  if (entry && entry.expires > Date.now()) return entry.value as T;
  responseCache.entries.delete(key);

  let request = responseCache.pending.get(key);
  if (!request) {
    const generation = responseCache.generation;
    const sectionGeneration = responseCache.sectionGenerations.get(section) ?? 0;
    request = load().then(value => {
      if (generation === responseCache.generation && sectionGeneration === (responseCache.sectionGenerations.get(section) ?? 0)) {
        if (responseCache.entries.size >= 100) responseCache.entries.delete(responseCache.entries.keys().next().value!);
        responseCache.entries.set(key, { value, expires: Date.now() + cacheTtl });
      }
      return value;
    }).finally(() => {
      if (responseCache.pending.get(key) === request) responseCache.pending.delete(key);
    });
    responseCache.pending.set(key, request);
  }
  return request as Promise<T>;
}

/** Clear all cached sections, or only the sections whose underlying data changed. */
export function invalidateStarServerCache(sections?: readonly string[]) {
  if (!sections) {
    responseCache.generation++;
    responseCache.entries.clear();
    responseCache.pending.clear();
    return;
  }

  const invalidated = new Set(sections);
  for (const section of invalidated) {
    responseCache.sectionGenerations.set(section, (responseCache.sectionGenerations.get(section) ?? 0) + 1);
  }
  for (const key of responseCache.entries.keys()) {
    if (invalidated.has(sectionFromKey(key))) responseCache.entries.delete(key);
  }
  for (const key of responseCache.pending.keys()) {
    if (invalidated.has(sectionFromKey(key))) responseCache.pending.delete(key);
  }
}
