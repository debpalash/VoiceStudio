import { Store } from '@tanstack/store';

/**
 * "Start creating > Dubbing" asks for a new project, while the sidebar's Dubbing
 * returns to the open one (#5029). The dubbing page answers the request.
 */
export const dubNewProjectRequest = new Store(false);

export const requestNewDubProject = () => dubNewProjectRequest.setState(() => true);
