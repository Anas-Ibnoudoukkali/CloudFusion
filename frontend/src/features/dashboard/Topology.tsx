import { Braces, Cloud, GitFork, Layers3, Workflow } from 'lucide-react'
import { Hint, Panel } from '../../components/ui/primitives'

const nodes = [
  { key: 'source', title: 'GitHub', note: 'Repository', icon: GitFork },
  { key: 'orchestrator', title: 'CloudFusion', note: 'Configuration', icon: Layers3 },
  { key: 'pipeline', title: 'Jenkins', note: 'Pipeline', icon: Workflow },
  { key: 'aws', title: 'AWS EKS', note: 'Kubernetes', icon: Cloud },
  { key: 'oci', title: 'OCI OKE', note: 'Kubernetes', icon: Cloud },
  { key: 'report', title: 'Report', note: 'Benchmark', icon: Braces },
]

export function Topology() {
  return <Panel title="Infrastructure topology" description="Source, pipeline, cloud targets and report"
    className="topology-panel" action={<div className="topology-legend">
      <span>Conceptual</span><Hint label="About the topology">This diagram describes the planned workflow. Service health and recorded activity appear elsewhere on the overview.</Hint>
    </div>}>
    <figure className="topology" aria-label="Conceptual architecture. GitHub repository feeds CloudFusion, which submits a Jenkins pipeline to AWS EKS and OCI OKE. Provider results feed an evaluation report.">
      <svg className="topology-lines" viewBox="0 0 1000 200" preserveAspectRatio="none" aria-hidden="true">
        <path d="M100 100H500 M500 100H578Q590 100 590 88V62Q590 50 602 50H700 M500 100H578Q590 100 590 112V138Q590 150 602 150H700 M700 50H798Q810 50 810 62V88Q810 100 822 100H900 M700 150H798Q810 150 810 138V112Q810 100 822 100H900" />
        <path d="m192 95 6 5-6 5m200-10 6 5-6 5m205-60 6 5-6 5m0 90 6 5-6 5m219-60 6 5-6 5" />
      </svg>
      {nodes.map(({ key, title, note, icon: Icon }) => <div className={`topology-node topology-${key}`} key={key}>
        <div className="topology-icon"><Icon size={18} strokeWidth={1.6} aria-hidden="true" /></div>
        <div><strong>{title}</strong><small>{note}</small></div>
      </div>)}
    </figure>
  </Panel>
}
