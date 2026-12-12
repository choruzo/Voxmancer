import { BrowserRouter, Route, Routes } from "react-router-dom";

import {
  ApiProvider,
  AuthProvider,
  BackendProvider,
  ConnectionProvider,
  ThemeProvider,
} from "./app/context";
import { AppShell } from "./app/AppShell";
import { ErrorBoundary } from "./app/ErrorBoundary";
import { DashboardPage } from "./pages/DashboardPage";
import { JobsPage } from "./pages/JobsPage";
import { LivePage } from "./pages/LivePage";
import { NewTranscriptionPage } from "./pages/NewTranscriptionPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { SearchPage } from "./pages/SearchPage";
import { SettingsPage } from "./pages/SettingsPage";
import { TranscriptPage } from "./pages/TranscriptPage";

export function App() {
  return (
    <ThemeProvider>
      <ConnectionProvider>
        <AuthProvider>
          <ApiProvider>
            <BackendProvider>
              <ErrorBoundary>
                <BrowserRouter>
                  <Routes>
                  <Route element={<AppShell />}>
                    <Route index element={<DashboardPage />} />
                    <Route path="new" element={<NewTranscriptionPage />} />
                    <Route path="live" element={<LivePage />} />
                    <Route path="jobs" element={<JobsPage />} />
                    <Route path="search" element={<SearchPage />} />
                    <Route path="jobs/:jobId" element={<TranscriptPage />} />
                    <Route path="settings" element={<SettingsPage />} />
                    <Route path="*" element={<NotFoundPage />} />
                  </Route>
                  </Routes>
                </BrowserRouter>
              </ErrorBoundary>
            </BackendProvider>
          </ApiProvider>
        </AuthProvider>
      </ConnectionProvider>
    </ThemeProvider>
  );
}
