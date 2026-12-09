import { PageHeader, Card, Skeleton } from "../components/ui";

export function DashboardPage() {
  return (
    <>
      <PageHeader
        title="Panel"
        subtitle="Estado real del backend, trabajos, audio procesado y RTF."
      />
      <div className="grid-4">
        {[0, 1, 2, 3].map((item) => (
          <Card key={item}>
            <Skeleton height={36} width="60%" />
          </Card>
        ))}
      </div>
      <Card title="Actividad" hint="Pendiente de implementar en M3.6.">
        <Skeleton height={120} />
      </Card>
    </>
  );
}
