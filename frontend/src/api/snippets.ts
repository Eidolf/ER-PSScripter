import client from './client';

export interface Snippet {
    id: number;
    name: string;
    description?: string;
    content: string;
    tags: string[];
    category?: string;
    source?: string;
    project_id?: number | null;
    created_at: string;
    has_embedding: boolean;
}

export interface SnippetCreate {
    name: string;
    description?: string;
    content: string;
    tags: string[];
    category?: string;
    source?: string;
    project_id?: number | null;
    relative_path?: string;
    is_duplicate?: boolean;
    parent_version_id?: number;
}

export interface SnippetVersion {
    id: number;
    snippet_id: number;
    version: number;
    name: string;
    description?: string;
    content: string;
    parent_version_id?: number;
    created_at: string;
}

export const getSnippets = async (): Promise<Snippet[]> => {
    const response = await client.get('/snippets/');
    return response.data;
};

export const getSnippet = async (id: number): Promise<Snippet> => {
    const response = await client.get(`/snippets/${id}`);
    return response.data;
};

export const getSnippetVersions = async (id: number): Promise<SnippetVersion[]> => {
    const response = await client.get(`/snippets/${id}/versions`);
    return response.data;
};

export const getSnippetVersion = async (id: number, versionId: number): Promise<SnippetVersion> => {
    const response = await client.get(`/snippets/${id}/versions/${versionId}`);
    return response.data;
};

export const createSnippet = async (snippet: SnippetCreate): Promise<Snippet> => {
    const response = await client.post('/snippets/', snippet);
    return response.data;
};

export const updateSnippet = async (id: number, snippet: Partial<SnippetCreate>): Promise<Snippet> => {
    const response = await client.put(`/snippets/${id}`, snippet);
    return response.data;
};

export const deleteSnippetVersion = async (id: number, versionId: number): Promise<SnippetVersion> => {
    const response = await client.delete(`/snippets/${id}/versions/${versionId}`);
    return response.data;
};

export const deleteSnippet = async (id: number): Promise<void> => {
    await client.delete(`/snippets/${id}`);
};

export const indexSnippet = async (id: number): Promise<Snippet> => {
    const response = await client.post(`/snippets/${id}/index`);
    return response.data;
};

export const analyzeFolder = async (folderPath: string): Promise<SnippetCreate[]> => {
    // Note: The backend endpoint expects 'folder_path' query param
    const response = await client.post('/snippets/analyze', null, {
        params: { folder_path: folderPath }
    });
    return response.data;
};

export const analyzeFiles = async (files: File[], splitFunctions: boolean = false): Promise<SnippetCreate[]> => {
    const formData = new FormData();
    files.forEach(file => {
        formData.append('files', file);
    });

    const response = await client.post('/snippets/analyze/upload', formData, {
        headers: {
            'Content-Type': 'multipart/form-data',
        },
        params: {
            split_functions: splitFunctions
        }
    });
    return response.data;
};

export const getTags = async (): Promise<string[]> => {
    const response = await client.get('/snippets/tags');
    return response.data;
};

export const deleteTag = async (tagName: string): Promise<void> => {
    await client.delete(`/tags/${encodeURIComponent(tagName)}`);
};
