import { Link } from "react-router-dom";

import { PageHeader, EmptyState } from "../components/ui";

export function NotFoundPage() {
  return (
    <>
      <PageHeader title="Página no encontrada" />
      <EmptyState
        title="Esta ruta no existe"
        action={
          <Link className="btn btn-primary" to="/">
            Volver al panel
          </Link>
        }
      >
        Comprueba la dirección o vuelve al inicio.
      </EmptyState>
    </>
  );
}
