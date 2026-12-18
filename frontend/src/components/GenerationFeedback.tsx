import { useState } from 'react';
import axios from 'axios';
import { submitGenerationFeedback } from '../api/generator';
import type { FeedbackCategory, GenerationContext } from '../api/generator';

export default function GenerationFeedback({ context }: { context: GenerationContext }) {
    const [corrected, setCorrected] = useState(false);
    const [category, setCategory] = useState<FeedbackCategory | ''>('');
    const [reason, setReason] = useState('');
    const [includeDiff, setIncludeDiff] = useState(false);
    const [correctedCode, setCorrectedCode] = useState('');
    const [saving, setSaving] = useState(false);
    const [submitted, setSubmitted] = useState(false);
    const [error, setError] = useState('');
    const correctionTooLong = Array.from(correctedCode).length > 50000;

    const submit = async (outcome: 'usable' | 'corrected') => {
        setSaving(true);
        setError('');
        try {
            await submitGenerationFeedback(context, outcome, outcome === 'corrected' ? {
                category: category || undefined,
                reason: reason.trim() || undefined,
                correctedCode: includeDiff ? correctedCode : undefined,
            } : undefined);
            setSubmitted(true);
        } catch (err) {
            console.error('Failed to submit generation feedback', err);
            const detail: unknown = axios.isAxiosError(err) ? err.response?.data?.detail : undefined;
            setError(typeof detail === 'string' ? detail : 'Feedback could not be saved. Check your connection and the 50,000-character limit per code snapshot.');
        } finally {
            setSaving(false);
        }
    };

    return (
        <section className="max-h-[55vh] min-h-0 shrink overflow-y-auto rounded-lg border border-gray-200 dark:border-gray-700 p-3 text-sm text-gray-800 dark:text-gray-200">
            {submitted ? <p role="status">Feedback saved. Corrections remain unverified until reviewed.</p> : (
                <>
                    <p className="mb-2 font-semibold">Feedback on the latest generated result</p>
                    <div className="flex gap-2">
                        <button type="button" disabled={saving} onClick={() => void submit('usable')} className="rounded bg-green-700 px-3 py-1 text-white disabled:opacity-50">👍 Usable</button>
                        <button type="button" disabled={saving} onClick={() => setCorrected(true)} className="rounded bg-gray-600 px-3 py-1 text-white disabled:opacity-50">👎 Corrected</button>
                    </div>
                    {corrected && (
                        <div className="mt-3 flex flex-col gap-2">
                            <label>Category (optional)
                                <select value={category} onChange={e => setCategory(e.target.value as FeedbackCategory | '')} className="ml-2 rounded border p-1 dark:bg-gray-800">
                                    <option value="">Not specified</option>
                                    <option value="hallucination">Hallucination</option>
                                    <option value="wrong_property">Wrong property</option>
                                    <option value="wrong_type">Wrong data type</option>
                                    <option value="wrong_api">Wrong API</option>
                                    <option value="wrong_ui">Wrong UI</option>
                                    <option value="wrong_logic">Wrong logic</option>
                                    <option value="other">Other</option>
                                </select>
                            </label>
                            <label>Reason (optional)
                                <textarea value={reason} onChange={e => setReason(e.target.value)} maxLength={1000} className="mt-1 block w-full rounded border p-2 dark:bg-gray-800" rows={2} />
                            </label>
                            <label className="flex items-start gap-2">
                                <input type="checkbox" checked={includeDiff} onChange={e => setIncludeDiff(e.target.checked)} />
                                <span>Include a diff between the generated result and the corrected code entered below. Both snapshots are sent to the server; the diff may contain sensitive code or secrets.</span>
                            </label>
                            {includeDiff && (
                                <label>
                                    Corrected code for the diff
                                    <textarea
                                        value={correctedCode}
                                        onChange={e => setCorrectedCode(e.target.value)}
                                        rows={10}
                                        spellCheck={false}
                                        aria-required="true"
                                        aria-invalid={correctionTooLong}
                                        className="mt-1 block w-full resize-y rounded border p-2 font-mono dark:bg-gray-800"
                                        placeholder="Paste the complete corrected code here. The main editor will not be changed."
                                    />
                                    {!correctedCode.trim() && <span>Enter corrected code to include a diff.</span>}
                                    {correctionTooLong && <span role="alert" className="text-red-600 dark:text-red-400">Corrected code exceeds 50,000 characters. Shorten it or submit feedback without a diff.</span>}
                                </label>
                            )}
                            <p>Feedback is private and not automatically used as knowledge. A correction can be reviewed and converted using the knowledge facts API; see the project documentation. Do not include secrets in the reason or diff.</p>
                            <button type="button" disabled={saving || (includeDiff && (!correctedCode.trim() || correctionTooLong))} onClick={() => void submit('corrected')} className="self-start rounded bg-blue-700 px-3 py-1 text-white disabled:opacity-50">Submit correction feedback</button>
                        </div>
                    )}
                    {error && <p role="alert" className="mt-2 text-red-600 dark:text-red-400">{error}</p>}
                </>
            )}
        </section>
    );
}
