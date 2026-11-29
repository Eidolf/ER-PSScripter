import client from './client';

export interface SemanticValidation {
    status: 'checked' | 'partial' | 'findings' | 'unavailable';
    findings: Array<{
        code: string;
        message: string;
        command?: string;
        parameter?: string;
        line?: number;
        expected?: string;
        actual?: string;
    }>;
    metrics: {
        checked: number;
        unresolved: number;
        type_mismatches: number;
        mapping_mismatches: number;
    };
}

export interface GenerateRequest {
    prompt: string;
    snippet_ids: number[];
    project_id?: number;
    product?: string;
    product_version?: string;
    module_name?: string;
}

export interface GenerateResponse {
    content: string;
    explanation?: string;
    usage?: {
        prompt_tokens: number;
        completion_tokens: number;
        total_tokens: number;
    };
    rag_info?: {
        count: number;
        snippets: string[];
        knowledge_entities?: string[];
        reviewed_fact_ids?: number[];
        knowledge_conflicts?: number;
        validation?: {
            is_valid: boolean;
            confidence_score: number;
            verified_cmdlets: Array<{
                name: string;
                module?: string;
                trust_level: number;
                source_type: string;
                source_url?: string;
            }>;
            unverified_cmdlets: string[];
            traceable_sources: Array<{
                entity: string;
                url: string;
                source_type: string;
            }>;
            validation_message: string;
            semantics?: SemanticValidation;
        };
    };
    validation?: {
        is_valid: boolean;
        confidence_score: number;
        verified_cmdlets: Array<{
            name: string;
            module?: string;
            trust_level: number;
            source_type: string;
            source_url?: string;
        }>;
        unverified_cmdlets: string[];
        traceable_sources: Array<{
            entity: string;
            url: string;
            source_type: string;
        }>;
        validation_message: string;
    };
}


export const generateScript = async (request: GenerateRequest): Promise<GenerateResponse> => {
    // Increase timeout for AI generation as it might take longer than standard requests
    // Increase timeout for AI generation as it might take longer than standard requests
    const response = await client.post<GenerateResponse>('/generator/generate', request, {
        timeout: 60000 // 60 seconds
    });
    return response.data;
};
