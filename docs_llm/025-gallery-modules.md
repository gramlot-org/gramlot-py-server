# Hosting a separate gallery module

Document ID: **GP-025**. Updated: **2026-12-14**.

<a id="gp-025-005"></a>
## 005 · Python host integration

Block ID: **GP-025-005**.

Mount the module's actual pages directory as a separate application. Keep its
index, lesson sources, companions and resources together. The application
provides the navigation. The adapter serves those files directly.

<a id="gp-025-010"></a>
## 010 · Prerequisites and public resources

Block ID: **GP-025-010**.

Install the `gallery` extra for the examples site and the chosen adapter's
extra. Map only public resources. Use `requires` on a page for database and
storage operations. Build menus with the host's `supports_page` check.

<a id="gp-025-015"></a>
## 015 · Qualification and deployment

Block ID: **GP-025-015**.

Check nested paths, resources, lesson source and the actual PageStore transport
under the deployment prefix. Keep editing disabled on a public host. A local
run does not publish the site.

<a id="gp-025-020"></a>
## 020 · Common local preview

Block ID: **GP-025-020**.

Run `python -m gramlot_examples.site --server kajenn` with the matching
packages. The site in `gramlot-examples` owns the list of applications and
their page folders. See GP-035 for Invoice prerequisites.

<a id="gp-025-025"></a>
## 025 · Visual Editor documents

Block ID: **GP-025-025**.

An editor host owns its document keys and allowed Python paths. Restrict
write access to a trusted local workspace. Preview runs Python code.
