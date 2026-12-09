import { Component, type ErrorInfo, type ReactNode } from "react";

import { Button } from "../components/ui";

type Props = { children: ReactNode };
type State = { error: Error | null };

export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // Keep the message local; never send stack traces or transcript data away.
    console.error("Unhandled UI error", error.name, info.componentStack?.split("\n")[0]);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <main className="main" id="main">
        <div className="main-inner" style={{ maxWidth: 640, marginTop: "10vh" }}>
          <div className="banner banner-error" role="alert">
            <div>
              <div className="banner-title">La interfaz encontró un error</div>
              <div className="small">
                Recarga la página. Si persiste, revisa la consola del navegador y el estado
                del backend.
              </div>
            </div>
          </div>
          <div className="row" style={{ marginTop: "1rem" }}>
            <Button variant="primary" onClick={() => window.location.reload()}>
              Recargar
            </Button>
          </div>
        </div>
      </main>
    );
  }
}
