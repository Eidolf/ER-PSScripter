import type { SemanticValidation } from '../api/generator';

export default function SemanticValidationNotice({ report }: { report?: SemanticValidation }) {
    if (!report) return null;

    return (
        <div className="bg-amber-950 text-amber-100 px-4 py-2 text-sm" role="status">
            <p>
                Limited semantic checks: {report.status}. Checked: {report.metrics.checked};
                unresolved: {report.metrics.unresolved}. This does not verify overall script correctness.
            </p>
            {report.findings.map((finding, index) => (
                <p key={`${finding.code}-${index}`}>
                    {finding.code}: {finding.command && `${finding.command} `}
                    {finding.parameter && `-${finding.parameter} `}
                    {finding.line && `(line ${finding.line}) `}{finding.message}
                    {finding.expected && ` Expected ${finding.expected}, got ${finding.actual}.`}
                </p>
            ))}
        </div>
    );
}
