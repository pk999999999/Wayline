const pickup = document.querySelector('#id_pickup');
const destination = document.querySelector('#id_destination');
document.querySelector('#swap')?.addEventListener('click', () => {
    [pickup.value, destination.value] = [destination.value, pickup.value];
});
for (const button of document.querySelectorAll('.repeat')) {
    button.addEventListener('click', () => {
        pickup.value = button.dataset.pickup;
        destination.value = button.dataset.destination;
        pickup.focus();
        pickup.scrollIntoView({block:'center'});
    });
}

async function refreshTrip() {
    const current = document.querySelector('[data-refresh]');
    if (!current) return;
    if (!document.hidden) {
        const status = document.querySelector('#sync');
        try {
            const response = await fetch(location.href, {cache:'no-store'});
            if (!response.ok || response.redirected) throw Error();
            const page = new DOMParser().parseFromString(await response.text(), 'text/html');
            const next = page.querySelector('#snapshot');
            if (!next) throw Error();
            current.replaceWith(next);
            status.textContent = '';
        } catch {
            status.textContent = 'Updates paused. Refresh to check your trip.';
        }
    }
    setTimeout(refreshTrip, 12000);
}
if (document.querySelector('[data-refresh]')) setTimeout(refreshTrip, 12000);

const form = document.querySelector('#location');
if (form) {
    const button = form.querySelector('button');
    const status = form.querySelector('[role=status]');
    let timer;
    let sharing = false;
    async function publish(coords) {
        const body = new FormData(form);
        if (coords) {
            body.set('lat', coords.latitude);
            body.set('lon', coords.longitude);
        } else body.set('stop','1');
        const response = await fetch(form.action, {method:'POST', body});
        if (!response.ok || response.redirected) throw Error();
    }
    async function update() {
        button.disabled = true;
        try {
            const position = await new Promise((resolve, reject) =>
                navigator.geolocation.getCurrentPosition(resolve,reject,{timeout:10000}));
            await publish(position.coords);
            status.textContent = 'Location updated at ' + new Date().toLocaleTimeString();
            timer = setTimeout(update,15000);
        } catch {
            status.textContent = 'Location unavailable. Stop sharing or check your permissions.';
        } finally {
            button.disabled = false;
        }
    }
    button.addEventListener('click', async () => {
        if (!sharing) {
            sharing = true;
            button.textContent = 'Stop sharing';
            await update();
            return;
        }
        clearTimeout(timer);
        button.disabled = true;
        try {
            await publish(null);
            sharing = false;
            status.textContent = 'Location cleared.';
            button.textContent = 'Share location';
        } catch {
            status.textContent = 'Updates stopped. Could not confirm removal. Try again.';
        } finally {
            button.disabled = false;
        }
    });
}

const availability = document.querySelector('#availability');
if (availability) {
    const button = availability.querySelector('button');
    const message = availability.querySelector('[role=status]');
    let online = button.dataset.online === 'yes';
    let timer;

    async function report(coords) {
        const body = new FormData(availability);
        if (online) body.set('refresh','1');
        if (coords) {
            body.set('lat', coords.latitude);
            body.set('lon', coords.longitude);
        } else {
            body.set('stop','1');
        }
        const response = await fetch(availability.action, {method:'POST',body});
        if (!response.ok || response.redirected) throw Error();
        return response.json();
    }

    async function changeDuty(start) {
        clearTimeout(timer);
        button.disabled = true;
        try {
            if (start) {
                message.textContent = 'Checking pickup requests…';
                const position = await new Promise((resolve,reject) =>
                    navigator.geolocation.getCurrentPosition(resolve,reject,{timeout:9000, maximumAge:5000}));
                const result = await report(position.coords);
                if (result.trip) {
                    online = false;
                    location.assign('/trips/' + result.trip + '/');
                    return;
                }
                if (!result.online) {
                    online = false;
                    message.textContent = 'Offline · Go online to resume matching';
                    return;
                }
                online = true;
                message.textContent = 'Online · Waiting for a ride';
                timer = setTimeout(() => changeDuty(true), 15000);
            } else {
                const result = await report(null);
                if (result.trip) location.assign('/trips/' + result.trip + '/');
                online = false;
                message.textContent = 'Offline';
            }
        } catch {
            message.textContent = 'Could not update availability. Check GPS and refresh. Matching expires after 45 seconds without updates.';
        } finally {
            button.disabled = false;
            button.textContent = online ? 'Go offline' : 'Go online';
        }
    }
    button.addEventListener('click', () => changeDuty(!online));
    if (online) changeDuty(true);
}
