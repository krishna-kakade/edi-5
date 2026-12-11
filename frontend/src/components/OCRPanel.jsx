import React, { useState } from 'react';
import { Type, Copy, Check, FileQuestion } from 'lucide-react';

export default function OCRPanel({ ocrData, entities, artifactUrl }) {
  const [copied, setCopied] = useState(false);

  if (!ocrData) return null;

  const hasText = Boolean(ocrData.text && ocrData.text.trim().length > 0);
  const uniqueEntities = [];
  const seenEnt = new Set();
  if (Array.isArray(entities)) {
    for (const ent of entities) {
      const key = `${ent.text}|${ent.label}`;
      if (ent.text && !seenEnt.has(key)) {
        seenEnt.add(key);
        uniqueEntities.push(ent);
      }
    }
  }

  const handleCopy = () => {
    if (ocrData.text) {
      navigator.clipboard.writeText(ocrData.text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <div className="card">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '1rem' }}>
        <div className="card-title" style={{ margin: 0 }}>
          <Type size={17} color="var(--accent-blue)" />
          <span>Optical Character Recognition (OCR)</span>
        </div>

        {hasText && (
          <button
            onClick={handleCopy}
            className="btn-secondary"
            style={{ padding: '0.3rem 0.65rem', fontSize: '0.78rem' }}
          >
            {copied ? <Check size={13} color="#16a34a" /> : <Copy size={13} />}
            <span>{copied ? 'Copied' : 'Copy Text'}</span>
          </button>
        )}
      </div>

      {hasText ? (
        <div>
          <div style={{
            backgroundColor: 'var(--bg-secondary)',
            border: '1px solid var(--border-subtle)',
            borderRadius: '4px',
            padding: '0.85rem 1rem',
            fontFamily: 'var(--font-mono)',
            fontSize: '0.85rem',
            color: '#e2e8f0',
            lineHeight: 1.6,
            maxHeight: '160px',
            overflowY: 'auto',
            whiteSpace: 'pre-wrap'
          }}>
            {ocrData.text}
          </div>

          <div style={{ display: 'flex', gap: '1.25rem', marginTop: '0.75rem', fontSize: '0.78rem', color: 'var(--text-muted)' }}>
            <span>Engine: <strong style={{ color: '#fff' }}>{ocrData.engine || 'Standard'}</strong></span>
            <span>Confidence: <strong style={{ color: '#fff' }}>{ocrData.confidence || 0}%</strong></span>
            <span>Boxes detected: <strong style={{ color: '#fff' }}>{ocrData.boxes_count || 0}</strong></span>
          </div>

          {uniqueEntities.length > 0 && (
            <div style={{ marginTop: '0.9rem', paddingTop: '0.75rem', borderTop: '1px solid var(--border-subtle)' }}>
              <div style={{ fontSize: '0.74rem', color: 'var(--text-dim)', marginBottom: '0.45rem' }}>
                Extracted Named Entities (spaCy NER):
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem' }}>
                {uniqueEntities.slice(0, 14).map((ent, idx) => (
                  <span
                    key={idx}
                    style={{
                      fontSize: '0.72rem',
                      padding: '2px 7px',
                      borderRadius: '4px',
                      backgroundColor: 'var(--bg-secondary)',
                      border: '1px solid var(--border-subtle)',
                      color: 'var(--text-main)',
                      fontFamily: 'var(--font-mono)'
                    }}
                  >
                    {ent.text} <span style={{ color: 'var(--accent-blue)' }}>{ent.label}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      ) : (
        <div style={{
          padding: '1.5rem',
          textAlign: 'center',
          backgroundColor: 'var(--bg-secondary)',
          borderRadius: '4px',
          border: '1px dashed var(--border-subtle)',
          color: 'var(--text-dim)'
        }}>
          <FileQuestion size={22} style={{ margin: '0 auto 0.5rem', opacity: 0.5 }} />
          <p style={{ fontSize: '0.82rem' }}>{ocrData.explanation || 'No textual content was detected in this image.'}</p>
        </div>
      )}
    </div>
  );
}
