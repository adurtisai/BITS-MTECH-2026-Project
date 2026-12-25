import { useCallback, useEffect, useRef, useState } from "react";

type LoadingRequest = { id: number; title: string; detail: string };

export function useLoadingRequests() {
  const [requests, setRequests] = useState<LoadingRequest[]>([]);
  const nextId = useRef(0);
  const mounted = useRef(false);

  useEffect(() => {
    mounted.current = true;
    // React discards the list on unmount; late settlements must not write state.
    // Keep entries across StrictMode's effect replay while those calls still run.
    return () => { mounted.current = false; };
  }, []);

  const track = useCallback(<T,>(title: string, detail: string, promise: Promise<T>): Promise<T> => {
    const id = ++nextId.current;
    if (mounted.current) setRequests(previous => [...previous, { id, title, detail }]);
    return promise.finally(() => {
      if (mounted.current) setRequests(previous => previous.filter(request => request.id !== id));
    });
  }, []);

  return { requests, track };
}

export function LoadingStatus({ requests }: { requests: LoadingRequest[] }) {
  return (
    <div className="loading-status" role="status" aria-live="polite" aria-atomic="true">
      {requests.length > 0 && <>
        <div className="loading-title">Loading data: {requests.length} pending request{requests.length === 1 ? "" : "s"}</div>
        <ul>{requests.map(request => (
          <li key={request.id}><strong>{request.title}</strong><span>{request.detail}</span></li>
        ))}</ul>
      </>}
    </div>
  );
}

