// The only page of the app itself: it asks for the address, and waits until it answers.
// It cannot call the app. Sending the form is a navigation that main.rs reads.
const given = new URLSearchParams(location.search)
const byId = (id) => document.getElementById(id)
const connecting = given.get('connecting')

byId(connecting ? 'wait' : 'ask').hidden = false
if (connecting) {
  byId('host').textContent = connecting.replace('https://', '')
  byId('other').href = `index.html?${new URLSearchParams({ address: connecting })}`
} else {
  byId('address').value = given.get('address') ?? ''
  byId('start').checked = given.has('start')
  byId('error').hidden = !given.has('wrong')
  byId('address').focus()
}
