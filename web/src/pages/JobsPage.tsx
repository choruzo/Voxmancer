import { PageHeader, Card } from "../components/ui";

export function JobsPage() {
  return (
    <>
      <PageHeader title="Trabajos" subtitle="Listado, estado, cancelación y borrado." />
      <Card title="Listado" hint="Pendiente de implementar en M3.3.">
        <p className="muted">Esta vista se implementa en el hito M3.3.</p>
      </Card>
    </>
  );
}
