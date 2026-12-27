export function mirrorLock(lock: string, families: ReadonlySet<string>): string;
export function blockedFamilies(lock: string, get?: typeof fetch): Promise<Set<string>>;
