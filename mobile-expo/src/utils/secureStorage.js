import AsyncStorage from '@react-native-async-storage/async-storage';
import { requireOptionalNativeModule } from 'expo-modules-core';

let _warnedFallback = false;

// Uses native Keychain/Keystore when ExpoSecureStore (Expo Go / native build) or an
// app-level secure store bridge is available; falls back to AsyncStorage only when
// neither native secure storage nor a bridge is present.
const getSecureBridge = () => {
  const bridge = globalThis?.__budgetbotSecureStore;
  if (
    bridge &&
    typeof bridge.getItemAsync === 'function' &&
    typeof bridge.setItemAsync === 'function' &&
    typeof bridge.deleteItemAsync === 'function'
  ) {
    return bridge;
  }

  try {
    const nativeStore = requireOptionalNativeModule('ExpoSecureStore');
    if (
      nativeStore &&
      typeof nativeStore.getValueWithKeyAsync === 'function' &&
      typeof nativeStore.setValueWithKeyAsync === 'function' &&
      typeof nativeStore.deleteValueWithKeyAsync === 'function'
    ) {
      return {
        getItemAsync: (key) => nativeStore.getValueWithKeyAsync(key, {}),
        setItemAsync: (key, value) => nativeStore.setValueWithKeyAsync(value, key, {}),
        deleteItemAsync: (key) => nativeStore.deleteValueWithKeyAsync(key, {}),
      };
    }
  } catch {
    // Native ExpoSecureStore module not linked in this build
  }

  if (!_warnedFallback && typeof __DEV__ !== 'undefined' && __DEV__) {
    _warnedFallback = true;
    console.warn(
      '[BudgetBot Security] ExpoSecureStore native module is unavailable; falling back to AsyncStorage.'
    );
  }
  return null;
};

export async function getSecureItem(key) {
  const bridge = getSecureBridge();
  if (bridge) {
    try {
      const value = await bridge.getItemAsync(key);
      if (value != null) {
        // Ensure no leftover plaintext duplicate remains in AsyncStorage
        AsyncStorage.removeItem(key).catch(() => {});
        return value;
      }
    } catch {
      // Fallback to AsyncStorage below
    }
  }
  const legacy = await AsyncStorage.getItem(key);
  if (legacy != null && bridge) {
    try {
      await bridge.setItemAsync(key, legacy);
      await AsyncStorage.removeItem(key);
    } catch {
      // Keep legacy value readable
    }
  }
  return legacy;
}

export async function setSecureItem(key, value) {
  const bridge = getSecureBridge();
  if (bridge) {
    try {
      await bridge.setItemAsync(key, value);
      await AsyncStorage.removeItem(key);
      return;
    } catch {
      // Fallback below
    }
  }
  await AsyncStorage.setItem(key, value);
}

export async function deleteSecureItem(key) {
  const bridge = getSecureBridge();
  if (bridge) {
    try {
      await bridge.deleteItemAsync(key);
    } catch {
      // Ignore cleanup errors
    }
  }
  await AsyncStorage.removeItem(key);
}
