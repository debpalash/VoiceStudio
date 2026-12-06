# Saved dubbing projects

The Dubbing title bar shows the project as one split control. Its first half is
the open project's name, cut short past about 16rem (the full name is its
tooltip); it drops down that project's own actions: the name with **Save** and a
**Save as new project** icon, and, once the dub has segments, **Create Story**.
The folder half (**Switch project**) drops down every saved project, with a
search field past eight; each project's trash button appears when you point at
or focus its row, and the footer links to the Projects library. Deletion asks for confirmation and initially focuses Cancel. It waits
while a dubbing/rendering task or project load is active and prevents duplicate
submissions. A failed request retains the dialog for retry.

Deletion uses the existing project endpoint: only the saved database record is
removed. Media, voice profiles and rendered audio remain. If the deleted record
was open, its working draft stays available without the deleted saved ID.
The general Projects library retains its existing deletion controls.
