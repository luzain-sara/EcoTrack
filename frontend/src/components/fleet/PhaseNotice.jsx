import { Alert } from '../ui'

/** Marks a placeholder screen so nobody mistakes it for finished functionality. */
export default function PhaseNotice({ phase, children }) {
  return (
    <Alert type="info">
      <strong>Not implemented yet.</strong> {children} Planned for {phase}.
    </Alert>
  )
}
