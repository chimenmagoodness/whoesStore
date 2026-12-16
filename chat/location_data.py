COUNTRY_LOCATION_DATA = {
    "Nigeria": {
        "Abia": ["Aba", "Umuahia"],
        "Abuja Federal Capital Territory": ["Abuja", "Gwagwalada", "Kubwa"],
        "Adamawa": ["Yola", "Mubi", "Jimeta"],
        "Akwa Ibom": ["Uyo", "Eket", "Ikot Ekpene"],
        "Anambra": ["Awka", "Onitsha", "Nnewi"],
        "Bauchi": ["Bauchi", "Azare"],
        "Bayelsa": ["Yenagoa"],
        "Benue": ["Makurdi", "Gboko"],
        "Borno": ["Maiduguri", "Jere"],
        "Cross River": ["Calabar", "Ikom"],
        "Delta": ["Asaba", "Warri", "Sapele"],
        "Ebonyi": ["Abakaliki"],
        "Edo": ["Benin City", "Auchi"],
        "Ekiti": ["Ado-Ekiti", "Ikere-Ekiti"],
        "Enugu": ["Enugu", "Nsukka"],
        "Gombe": ["Gombe"],
        "Imo": ["Owerri", "Orlu"],
        "Jigawa": ["Dutse", "Hadejia"],
        "Kaduna": ["Kaduna", "Zaria", "Kafanchan"],
        "Kano": ["Kano", "Wudil"],
        "Katsina": ["Katsina", "Daura"],
        "Kebbi": ["Birnin Kebbi"],
        "Kogi": ["Lokoja", "Okene"],
        "Kwara": ["Ilorin", "Offa"],
        "Lagos": ["Lagos", "Ikeja", "Lekki", "Victoria Island", "Ikorodu", "Epe"],
        "Nasarawa": ["Lafia", "Keffi"],
        "Niger": ["Minna", "Bida", "Suleja"],
        "Ogun": ["Abeokuta", "Sagamu", "Ijebu-Ode", "Ota"],
        "Ondo": ["Akure", "Ondo", "Owo"],
        "Osun": ["Osogbo", "Ile-Ife"],
        "Oyo": ["Ibadan", "Ogbomosho", "Oyo"],
        "Plateau": ["Jos"],
        "Rivers": ["Port Harcourt", "Bonny", "Degema"],
        "Sokoto": ["Sokoto"],
        "Taraba": ["Jalingo"],
        "Yobe": ["Damaturu"],
        "Zamfara": ["Gusau"],
    },
    "Ghana": {
        "Ahafo": ["Goaso"],
        "Ashanti": ["Kumasi", "Obuasi", "Ejisu"],
        "Bono": ["Sunyani"],
        "Central": ["Cape Coast", "Winneba"],
        "Eastern": ["Koforidua"],
        "Greater Accra": ["Accra", "Tema", "Madina"],
        "Northern": ["Tamale"],
        "Upper East": ["Bolgatanga"],
        "Upper West": ["Wa"],
        "Volta": ["Ho", "Keta"],
        "Western": ["Sekondi-Takoradi", "Tarkwa"],
    },
    "Kenya": {
        "Nairobi County": ["Nairobi"],
        "Mombasa County": ["Mombasa"],
        "Kiambu County": ["Thika", "Kiambu", "Ruiru"],
        "Nakuru County": ["Nakuru"],
        "Kisumu County": ["Kisumu"],
        "Uasin Gishu County": ["Eldoret"],
        "Machakos County": ["Machakos", "Athi River"],
        "Kilifi County": ["Kilifi", "Malindi"],
    },
    "South Africa": {
        "Eastern Cape": ["Gqeberha", "East London", "Mthatha"],
        "Free State": ["Bloemfontein"],
        "Gauteng": ["Johannesburg", "Pretoria", "Soweto", "Centurion"],
        "KwaZulu-Natal": ["Durban", "Pietermaritzburg", "Richards Bay"],
        "Limpopo": ["Polokwane"],
        "Mpumalanga": ["Mbombela", "Emalahleni"],
        "Northern Cape": ["Kimberley"],
        "North West": ["Mahikeng", "Rustenburg"],
        "Western Cape": ["Cape Town", "Stellenbosch", "George"],
    },
    "United States": {
        "California": ["Los Angeles", "San Francisco", "San Diego", "Sacramento"],
        "Florida": ["Miami", "Orlando", "Tampa", "Jacksonville"],
        "Illinois": ["Chicago", "Springfield"],
        "New York": ["New York City", "Buffalo", "Albany"],
        "Texas": ["Houston", "Dallas", "Austin", "San Antonio"],
    },
    "United Kingdom": {
        "England": ["London", "Manchester", "Liverpool", "Birmingham"],
        "Northern Ireland": ["Belfast", "Derry"],
        "Scotland": ["Edinburgh", "Glasgow", "Aberdeen"],
        "Wales": ["Cardiff", "Swansea"],
    },
}


def validate_delivery_location(country, state, city):
    country = (country or '').strip()
    state = (state or '').strip()
    city = (city or '').strip()
    if not country:
        return True, ''
    states = COUNTRY_LOCATION_DATA.get(country)
    if states is None:
        return False, 'Choose a country from the list.'
    if state and state not in states:
        return False, 'Choose a state or region from the selected country.'
    if city:
        if not state:
            return False, 'Choose a state or region before choosing a city.'
        if city not in states.get(state, []):
            return False, 'Choose a city from the selected state or region.'
    return True, ''
