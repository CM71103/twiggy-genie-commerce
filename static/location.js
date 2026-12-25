/* Resolve the service city on the device before sharing coordinates with Twiggy. */
const deliveryCentres = {
  Bengaluru: [12.972, 77.595], Mumbai: [19.076, 72.878],
  Delhi: [28.614, 77.209], Hyderabad: [17.385, 78.487],
  Pune: [18.520, 73.857], Chennai: [13.083, 80.271]
};

function nearestDeliveryCity({latitude, longitude}) {
  let city, distance = Infinity;
  for (const [name, [lat, lon]] of Object.entries(deliveryCentres)) {
    const km = 111.2 * Math.hypot(latitude - lat,
      (longitude - lon) * Math.cos((lat + latitude) * Math.PI / 360));
    if (km < distance) {
      city = name;
      distance = km;
    }
  }
  return {city, distance};
}

function enableLocation(button, status, onDetect) {
  let requestId = 0;
  button.hidden = false;
  button.addEventListener('cancel-detection', () => {
    requestId++;
    button.disabled = false;
  });
  function report(message) {
    status.textContent = message;
    status.hidden = false;
  }
  button.addEventListener('click', async () => {
    if (!window.isSecureContext || !navigator.geolocation) {
      report('Location requires HTTPS and a supported browser. You can enter your city manually.');
      return;
    }
    const id = ++requestId;
    button.disabled = true;
    report('Waiting for your location…');
    try {
      const {coords} = await new Promise((resolve, reject) => {
        navigator.geolocation.getCurrentPosition(resolve, reject, {
          enableHighAccuracy: true, timeout: 15000, maximumAge: 30000
        });
      });
      if (id !== requestId) return;
      const {city, distance} = nearestDeliveryCity(coords);
      if (distance > 60) {
        report('You’re outside our delivery area. The nearest supported city is ' + city + '.');
        return;
      }
      report(onDetect(city, {latitude: coords.latitude, longitude: coords.longitude}));
    } catch (error) {
      if (id !== requestId) return;
      report(error.code === 1
        ? 'Location is blocked. Allow location in your browser’s site settings, then try again.'
        : 'Couldn’t get your location. Check device location services and try again.');
    } finally {
      if (id === requestId) button.disabled = false;
    }
  });
}
