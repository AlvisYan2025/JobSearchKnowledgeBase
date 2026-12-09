"""Model Context Protocol server: the same knowledge base, exposed as agent tools.

The tools are a thin layer over the services the REST API uses, so authentication,
scopes, per-user isolation and the audit log behave identically on both surfaces.
"""
