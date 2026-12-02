"""Safe lookup of a stored invoice file."""

import os

# The project root is the folder above approval/.
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resolve_invoice_file(stored_path, project_root=PROJECT_ROOT):
    """Return the absolute path of a stored invoice, or None if it is not safe.

    stored_path is saved relative to the project root, like "processed/a.pdf".
    None is returned if it is empty, if the file is missing, or if the real
    path (after following ".." and symlinks) is not inside processed/.
    """
    # Nothing saved means nothing to open.
    if stored_path is None or stored_path == "":
        return None

    # The only folder files may come from. realpath removes ".." and symlinks.
    allowed_folder = os.path.realpath(os.path.join(project_root, "processed"))

    # Join with the project root. (An absolute stored_path like /etc/passwd
    # replaces the root here, but the folder check below rejects it.)
    real_path = os.path.realpath(os.path.join(project_root, stored_path))

    # The real path must be inside processed/.
    if not real_path.startswith(allowed_folder + os.sep):
        return None

    # And it must be an actual file that still exists.
    if not os.path.isfile(real_path):
        return None

    return real_path
