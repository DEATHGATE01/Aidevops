import { useEffect, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import { BarChart2, AlertTriangle, CheckCircle, XCircle, MinusCircle, HelpCircle } from 'lucide-react'
import { getBillNewsAnalysis } from '../services/api'

// Color mapping for sentiment
const SENTIMENT_COLORS = {
  positive: 'var(--ok)',
  negative: 'var(--danger)',
  neutral: 'var(--text-2)',
}

// Color mapping for point type
const POINT_TYPE_ICONS = {
  agreement: <CheckCircle size={14} style={{ color: 'var(--ok)' }} />,
  disagreement: <AlertTriangle size={14} style={{ color: 'var(--danger)' }} />,
  neutral: <HelpCircle size={14} style={{ color: 'var(--text-2)' }} />,
}

export default function BillNewsAnalysisPanel({ billId }) {
  const [analysis, setAnalysis] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError('')
    getBillNewsAnalysis(billId)
      .then((data) => {
        if (cancelled) return
        setAnalysis(data?.analysis || null)
      })
      .catch((err) => {
        if (!cancelled) setError(err?.response?.data?.error || err?.message || 'Could not load news analysis.')
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => { cancelled = true }
  }, [billId])

  if (loading) {
    return (
      <div style={{ textAlign: 'center', padding: '2rem 0' }}>
        <span className="spinner-ring" style={{ width: 24, height: 24, borderWidth: 2 }} />
        <p style={{ marginTop: '0.75rem', fontSize: '0.8rem', color: 'var(--text-2)' }}>
          Analyzing news coverage…
        </p>
      </div>
    )
  }

  if (error) {
    return (
      <div style={{ padding: '1rem 0' }}>
        <p role="alert" style={{ color: 'var(--danger)', fontSize: '0.8rem' }}>⚠️ {error}</p>
      </div>
    )
  }

  if (!analysis) {
    return (
      <div style={{ padding: '1rem 0', textAlign: 'center' }}>
        <p style={{ fontSize: '0.85rem', color: 'var(--text-2)' }}>No news analysis available yet.</p>
      </div>
    )
  }

  const { consensus, sentiment, source_diversity, key_points } = analysis
  const totalSentiment = sentiment?.total || 0

  return (
    <div className="news-analysis-panel" style={{ borderTop: '1px solid var(--border)', marginTop: '1.5rem', paddingTop: '1.5rem' }}>
      {/* Header */}
      <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem', marginBottom: '1rem' }}>
        <BarChart2 size={18} style={{ color: 'var(--accent)' }} />
        <h3 style={{ margin: 0, fontSize: '1rem', fontWeight: 600 }}>Multi-Source News Analysis</h3>
        {source_diversity?.count && (
          <span className="badge badge-vidhan" style={{ fontSize: '0.7rem' }}>
            {source_diversity.count} source{source_diversity.count !== 1 ? 's' : ''}
          </span>
        )}
      </div>

      {/* Consensus Conclusion */}
      {consensus && (
        <div style={{ 
          background: 'var(--surface-2)', 
          border: '1px solid var(--border)', 
          borderRadius: '8px', 
          padding: '1rem', 
          marginBottom: '1rem' 
        }}>
          <p style={{ margin: 0, fontSize: '0.88rem', lineHeight: 1.5 }}>
            <strong>Consensus: </strong>{consensus}
          </p>
        </div>
      )}

      {/* Sentiment Breakdown */}
      {totalSentiment > 0 && (
        <div style={{ marginBottom: '1rem' }}>
          <p style={{ margin: '0 0 0.5rem', fontSize: '0.78rem', color: 'var(--text-2)', fontWeight: 500 }}>
            Sentiment Breakdown ({totalSentiment} articles)
          </p>
          <div style={{ display: 'flex', gap: '0.5rem', flexWrap: 'wrap' }}>
            {sentiment.positive > 0 && (
              <div style={{ 
                display: 'flex', 
                alignItems: 'center', 
                gap: '0.35rem',
                background: 'rgba(16, 185, 129, 0.1)',
                border: '1px solid var(--ok)',
                borderRadius: '6px',
                padding: '0.35rem 0.6rem'
              }}>
                <CheckCircle size={12} style={{ color: 'var(--ok)' }} />
                <span style={{ fontSize: '0.75rem', color: 'var(--ok)' }}>Positive: {sentiment.positive}</span>
              </div>
            )}
            {sentiment.neutral > 0 && (
              <div style={{ 
                display: 'flex', 
                alignItems: 'center', 
                gap: '0.35rem',
                background: 'var(--surface-2)',
                border: '1px solid var(--border)',
                borderRadius: '6px',
                padding: '0.35rem 0.6rem'
              }}>
                <MinusCircle size={12} style={{ color: 'var(--text-2)' }} />
                <span style={{ fontSize: '0.75rem', color: 'var(--text-2)' }}>Neutral: {sentiment.neutral}</span>
              </div>
            )}
            {sentiment.negative > 0 && (
              <div style={{ 
                display: 'flex', 
                alignItems: 'center', 
                gap: '0.35rem',
                background: 'rgba(239, 68, 68, 0.1)',
                border: '1px solid var(--danger)',
                borderRadius: '6px',
                padding: '0.35rem 0.6rem'
              }}>
                <XCircle size={12} style={{ color: 'var(--danger)' }} />
                <span style={{ fontSize: '0.75rem', color: 'var(--danger)' }}>Negative: {sentiment.negative}</span>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Source Diversity */}
      {source_diversity?.sources?.length > 0 && (
        <div style={{ marginBottom: '1rem' }}>
          <p style={{ margin: '0 0 0.5rem', fontSize: '0.78rem', color: 'var(--text-2)', fontWeight: 500 }}>
            Sources
          </p>
          <div style={{ display: 'flex', gap: '0.4rem', flexWrap: 'wrap' }}>
            {source_diversity.sources.map((src, idx) => (
              <span key={idx} className="chip" style={{ fontSize: '0.7rem' }}>
                {src.name} ({src.count})
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Key Points - Agreements & Disagreements */}
      {key_points?.length > 0 && (
        <div>
          <p style={{ margin: '0 0 0.5rem', fontSize: '0.78rem', color: 'var(--text-2)', fontWeight: 500 }}>
            Key Points of Agreement & Disagreement
          </p>
          <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
            {key_points.map((kp, idx) => {
              const type = kp.type || 'neutral'
              const Icon = POINT_TYPE_ICONS[type] || POINT_TYPE_ICONS.neutral
              const typeLabel = type.charAt(0).toUpperCase() + type.slice(1)
              return (
                <div key={idx} style={{ 
                  background: 'var(--surface-2)', 
                  border: '1px solid var(--border)', 
                  borderRadius: '8px', 
                  padding: '0.75rem 1rem',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: '0.4rem'
                }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}>
                    {Icon}
                    <span style={{ 
                      fontSize: '0.72rem', 
                      fontWeight: 600, 
                      textTransform: 'uppercase',
                      letterSpacing: '0.03em',
                      color: type === 'agreement' ? 'var(--ok)' : type === 'disagreement' ? 'var(--danger)' : 'var(--text-2)'
                    }}>
                      {typeLabel}
                    </span>
                    {kp.supporting_sources?.length > 0 && (
                      <span style={{ 
                        fontSize: '0.68rem', 
                        color: 'var(--text-3)',
                        background: 'var(--surface-3)',
                        padding: '0.15rem 0.4rem',
                        borderRadius: '4px'
                      }}>
                        {kp.supporting_sources.join(', ')}
                      </span>
                    )}
                  </div>
                  <p style={{ margin: 0, fontSize: '0.82rem', lineHeight: 1.5 }}>{kp.point}</p>
                </div>
              )
            })}
          </div>
        </div>
      )}

      {/* Disclaimer */}
      <p style={{ 
        margin: '1rem 0 0', 
        fontSize: '0.7rem', 
        color: 'var(--text-3)',
        fontStyle: 'italic'
      }}>
        Analysis generated from {source_diversity?.count || 0} news sources via local LLM (ollama/llama3.2:3b). 
        All sources treated equally — no editorial weighting. Conclusions are point-based syntheses of headline content.
      </p>
    </div>
  )
}