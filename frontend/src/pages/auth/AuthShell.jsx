export default function AuthShell({ title, children }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 p-4">
      <div className="w-full max-w-sm">
        <div className="mb-4 text-center">
          <p className="text-2xl font-bold text-emerald-700">SmartWaste</p>
          <p className="text-sm text-slate-500">Report and track waste problems in Bengaluru</p>
        </div>
        <div className="card space-y-4">
          <h1 className="text-lg font-bold">{title}</h1>
          {children}
        </div>
        <p className="mt-4 text-center text-xs text-slate-400">Academic prototype. Not an official BBMP service.</p>
      </div>
    </main>
  )
}
