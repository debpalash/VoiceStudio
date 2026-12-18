import { cloneSettingsStore, setCloneSetting } from './clone-settings';

// Spoken content matches the two bundled recordings. Caramel-2 speaks English only.
export const CARAMEL_SCRIPT = `Wait, you thought I was in a recording studio? <p:500> I'm Caramel Two, running offline on a laptop.

I speak English only. In Voice Studio, you can choose between two voices and six tones.`;

export function loadCaramelSample() {
  setCloneSetting('text', CARAMEL_SCRIPT);
}

export function syncCaramelSample(engineId: string) {
  const { text } = cloneSettingsStore.state;
  if (engineId === 'caramel-2') {
    if (!text.trim()) loadCaramelSample();
  } else if (text === CARAMEL_SCRIPT) {
    setCloneSetting('text', '');
  }
}
