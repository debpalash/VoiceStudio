import { integrationSlug } from '@shared/config/integration-catalog';
import { connectorSetup } from './build';
import { ASSISTANT_CONNECTORS } from './assistants';
import { CODING_CONNECTORS } from './coding';
import { PLATFORM_CONNECTORS } from './platforms';
import type { ConnectorEntry } from './types';
import type { IntegrationSetup } from '../setup-registry';

export const CONNECTORS: readonly ConnectorEntry[] = [
  ...CODING_CONNECTORS,
  ...ASSISTANT_CONNECTORS,
  ...PLATFORM_CONNECTORS,
];

/** Setup-registry entries keyed by slug. */
export function connectorSetups(): Record<string, IntegrationSetup> {
  return Object.fromEntries(
    CONNECTORS.map((entry) => [integrationSlug(entry.name), connectorSetup(entry)]),
  );
}
