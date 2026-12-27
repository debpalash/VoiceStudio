export function mirrorLock(text: string, hosts: ReadonlySet<string>): string;
export function blockedHosts(lock: string, get?: typeof fetch): Promise<Set<string>>;
