import type { QuerySSEEvent } from '../../api/types';

interface Props {
  events: QuerySSEEvent[];
  status: 'running' | 'done' | 'error' | 'cancelled';
}

export default function StepLedger({ events, status }: Props) {
  // If no events yet and it's running, show a placeholder
  if (events.length === 0 && status === 'running') {
    return (
      <div className="relative pl-4 py-1">
        {/* Active drawing line */}
        <div className="absolute left-0 top-0 w-0.5 bg-accent-cyan origin-top animate-draw-down" />
        <div className="text-xs font-mono text-primary-muted animate-pulse">
          agent connecting...
        </div>
      </div>
    );
  }

  return (
    <div className="relative pl-4 space-y-1.5 py-1">
      {/* Background track line */}
      <div className="absolute left-0 top-0 bottom-0 w-0.5 bg-slate-hairline rounded-full" />
      
      {/* Active progress line over the track */}
      {status === 'running' && (
        <div className="absolute left-0 top-0 w-0.5 bg-accent-cyan origin-top animate-draw-down rounded-full" />
      )}
      {/* Completed line */}
      {status === 'done' && (
        <div className="absolute left-0 top-0 bottom-0 w-0.5 bg-primary-muted opacity-50 rounded-full" />
      )}
      {/* Error line */}
      {status === 'error' && (
        <div className="absolute left-0 top-0 bottom-0 w-0.5 bg-semantic-error rounded-full" />
      )}

      {events.map((ev, i) => {
        const isRepair = ev.step === 'repair';
        const isError = ev.step === 'error' || ev.status === 'error';
        
        return (
          <div 
            key={`${ev.step}-${i}`} 
            className={`text-xs font-mono flex items-start gap-2 animate-fade-slide-in ${
              isRepair ? 'pl-4 text-semantic-amber' : 
              isError ? 'text-semantic-error' : 
              'text-primary-muted'
            }`}
          >
            {/* The bullet / step indicator */}
            <span className="w-[80px] shrink-0 font-semibold">
              {ev.step}
            </span>
            
            {/* Payload summary */}
            <span className="truncate flex-1 opacity-80">
              {ev.step === 'understand' && `Found ${ev.payload.relevant_tables?.length || 0} tables`}
              {ev.step === 'generate' && `Generated SQL`}
              {ev.step === 'validate' && ev.payload.ok && `Validated ok`}
              {ev.step === 'validate' && !ev.payload.ok && `Validation failed: ${ev.payload.reason}`}
              {ev.step === 'execute' && `Executed in ${ev.payload.duration_ms}ms`}
              {ev.step === 'repair' && `Attempt ${ev.payload.attempt}: ${ev.payload.db_error}`}
              {ev.step === 'answer' && `Constructing response`}
              {ev.step === 'error' && ev.payload.message}
            </span>
          </div>
        );
      })}

      {status === 'running' && events.length > 0 && (
        <div className="text-xs font-mono text-accent-cyan animate-pulse flex items-start gap-2 pt-1">
          <span className="w-[80px] shrink-0">...</span>
        </div>
      )}
    </div>
  );
}
