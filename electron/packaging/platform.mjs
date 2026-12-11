// electron-builder names the Mac App Store build's platform `mas`, not `darwin`.
// Packaging hooks that choose a host toolchain or bundle layout must treat it
// as macOS, or every MAS build fails (or lays out files for another OS).
export function packagePlatform(context) {
  const platform = context.electronPlatformName;
  return platform === 'mas' ? 'darwin' : platform;
}
