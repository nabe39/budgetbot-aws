import React from 'react';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { LanguageProvider } from './src/context/LanguageContext';
import { AuthProvider } from './src/context/AuthContext';
import { UploadProvider } from './src/context/UploadContext';
import AppNavigator from './src/navigation/AppNavigator';
import ReviewModal from './src/components/ReviewModal';

export default function App() {
  return (
    <SafeAreaProvider>
      <LanguageProvider>
        <AuthProvider>
          <UploadProvider>
            <StatusBar style="dark" />
            <AppNavigator />
            <ReviewModal />
          </UploadProvider>
        </AuthProvider>
      </LanguageProvider>
    </SafeAreaProvider>
  );
}
