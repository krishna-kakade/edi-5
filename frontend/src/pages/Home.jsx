import React from 'react';
import UploadZone from '../components/UploadZone';
import { Cpu, Binary, Search, Clock, Trash2, ArrowUpRight, AlertCircle } from 'lucide-react';

export default function Home({
  onStartAnalysis,
  isAnalyzing,
  onTriggerDemo,
  recentAnalyses,
  onSelectAnalysis,
  onDeleteAnalysis,
  errorMessage
}) {
  const getStatusBadgeClass = (status) => {
    if (status === 'Likely Authentic') return 'badge-authentic';
    if (status === 'Potentially Suspicious') return 'badge-suspicious';
    if (status === 'Highly Suspicious') return 'badge-fake';
    return 'badge-neutral';
  };

  return (
    <div style={{ padding: '3rem 0 5rem' }}>
      <div className="container">
        {errorMessage && (
          <div style={{
            maxWidth: '820px',
            margin: '0 auto 1.5rem',
            backgroundColor: 'rgba(220, 38, 38, 0.1)',
            border: '1px solid rgba(220, 38, 38, 0.35)',
            color: '#fca5a5',
            padding: '0.75rem 1rem',
            borderRadius: '6px',
            display: 'flex',
            alignItems: 'center',
            gap: '0.6rem',
            fontSize: '0.85rem'
          }}>
            <AlertCircle size={16} color="#dc2626" style={{ flexShrink: 0 }} />
            <span>{errorMessage}</span>
          </div>
        )}

        {/* Upload Hero */}
        <UploadZone
          onStartAnalysis={onStartAnalysis}
          isAnalyzing={isAnalyzing}
          onTriggerDemo={onTriggerDemo}
        />

        {/* Recent Forensic Investigations from SQLite */}
        {Array.isArray(recentAnalyses) && recentAnalyses.length > 0 && (
          <div style={{ maxWidth: '960px', margin: '3.5rem auto 0' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '1rem' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                <Clock size={17} color="var(--accent-blue)" />
                <h3 style={{ fontSize: '1.1rem', fontWeight: 600, color: '#fff' }}>
                  Recent Investigations
                </h3>
              </div>
              <span style={{ fontSize: '0.76rem', color: 'var(--text-dim)', fontFamily: 'var(--font-mono)' }}>
                {recentAnalyses.length} stored records
              </span>
            </div>

            <div className="card" style={{ padding: '0.5rem' }}>
              <div style={{ display: 'flex', flexDirection: 'column', divideY: '1px solid var(--border-subtle)' }}>
                {recentAnalyses.slice(0, 8).map((item, idx) => (
                  <div
                    key={item.id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: '1rem',
                      padding: '0.75rem 1rem',
                      borderTop: idx > 0 ? '1px solid var(--border-subtle)' : 'none',
                      flexWrap: 'wrap'
                    }}
                  >
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.15rem', minWidth: '200px', flex: 1 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                        <span style={{ fontSize: '0.88rem', fontWeight: 600, color: 'var(--text-main)' }}>
                          {item.original_filename}
                        </span>
                        {item.is_demo && (
                          <span className="badge badge-demo" style={{ fontSize: '0.65rem', padding: '1px 5px' }}>
                            SAMPLE
                          </span>
                        )}
                      </div>
                      <span style={{ fontSize: '0.73rem', color: 'var(--text-dim)', fontFamily: 'var(--font-mono)' }}>
                        {new Date(item.created_at).toLocaleString()} · ID: {item.id.slice(0, 8)}
                      </span>
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: '0.85rem' }}>
                      {item.overall_score !== null && item.overall_score !== undefined && (
                        <span style={{ fontSize: '0.82rem', fontFamily: 'var(--font-mono)', color: 'var(--text-main)' }}>
                          {Math.round(item.overall_score)}/100
                        </span>
                      )}

                      <span className={`badge ${getStatusBadgeClass(item.authenticity_status)}`} style={{ fontSize: '0.7rem' }}>
                        {item.authenticity_status || item.status}
                      </span>

                      <button
                        type="button"
                        onClick={() => onSelectAnalysis(item.id)}
                        className="btn-secondary"
                        style={{ padding: '0.35rem 0.7rem', fontSize: '0.76rem' }}
                      >
                        <span>Inspect</span>
                        <ArrowUpRight size={13} />
                      </button>

                      <button
                        type="button"
                        onClick={() => onDeleteAnalysis(item.id)}
                        title="Delete record"
                        style={{ color: 'var(--text-dim)', padding: '0.35rem', borderRadius: '4px' }}
                      >
                        <Trash2 size={14} />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>
        )}

        {/* Multimodal Methodology Pillars */}
        <div style={{ marginTop: '4.5rem' }}>
          <div style={{ textAlign: 'center', marginBottom: '2.5rem' }}>
            <h3 style={{ fontSize: '1.5rem', fontWeight: 700, color: '#fff', marginBottom: '0.5rem' }}>
              Multimodal Forensic Verification Framework
            </h3>
            <p style={{ fontSize: '0.9rem', color: 'var(--text-muted)', maxWidth: '600px', margin: '0 auto' }}>
              VisionGuard combines low-level pixel analysis, frequency spectrum forensics,
              neural classification, and live semantic verification into an explainable decision engine.
            </p>
          </div>

          <div style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))',
            gap: '1.5rem'
          }}>
            <div className="card">
              <div style={{
                padding: '8px',
                borderRadius: '8px',
                backgroundColor: 'rgba(59, 130, 246, 0.12)',
                display: 'inline-flex',
                marginBottom: '1rem'
              }}>
                <Cpu size={20} color="var(--accent-blue)" />
              </div>
              <h4 style={{ fontSize: '1rem', fontWeight: 600, color: '#fff', marginBottom: '0.4rem' }}>
                Error Level & Clone Analysis
              </h4>
              <p style={{ fontSize: '0.82rem', color: 'var(--text-muted)', lineHeight: 1.5 }}>
                Computes texture-adaptive JPEG recompression differentials and spatially clustered SIFT/ORB keypoint matching to expose digital splicing and cloning.
              </p>
            </div>

            <div className="card">
              <div style={{
                padding: '8px',
                borderRadius: '8px',
                backgroundColor: 'rgba(59, 130, 246, 0.12)',
                display: 'inline-flex',
                marginBottom: '1rem'
              }}>
                <Binary size={20} color="var(--accent-blue)" />
              </div>
              <h4 style={{ fontSize: '1rem', fontWeight: 600, color: '#fff', marginBottom: '0.4rem' }}>
                Neural AI & 2D FFT Forensics
              </h4>
              <p style={{ fontSize: '0.82rem', color: 'var(--text-muted)', lineHeight: 1.5 }}>
                Combines pretrained SigLIP synthetic vision classification with 2D Fourier annular spectrum decomposition and SRM noise residual telemetry.
              </p>
            </div>

            <div className="card">
              <div style={{
                padding: '8px',
                borderRadius: '8px',
                backgroundColor: 'rgba(59, 130, 246, 0.12)',
                display: 'inline-flex',
                marginBottom: '1rem'
              }}>
                <Search size={20} color="var(--accent-blue)" />
              </div>
              <h4 style={{ fontSize: '1rem', fontWeight: 600, color: '#fff', marginBottom: '0.4rem' }}>
                Layout-Aware OCR & Live NLI
              </h4>
              <p style={{ fontSize: '0.82rem', color: 'var(--text-muted)', lineHeight: 1.5 }}>
                Reconstructs multi-column text blocks, extracts named entities with spaCy, and cross-checks claims against live Wikipedia evidence via DeBERTa-v3 NLI.
              </p>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
